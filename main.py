"""
Ultra Media Bot + Lawctopus Law School — Merged
Fixes: entity-too-large (Pyrogram for >50 MB), speed (2 MB chunks, 16 concurrent frags),
       download+upload progress, /extract with "Extract Full", HTML course pinning.
Railway-compatible version.
"""
import os, asyncio, time, json, re, logging, shutil, textwrap
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import aiofiles
import httpx
import requests
import yt_dlp
from telegram import (
    Update, InlineKeyboardMarkup, InlineKeyboardButton, InputFile, BotCommand,
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters,
)
from telegram.constants import ParseMode
from telegram.error import RetryAfter, BadRequest

logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════════════════════
BOT_TOKEN    = os.environ["BOT_TOKEN"]
AUTH_USER_ID = int(os.environ.get("AUTH_USER_ID", "0"))
API_ID       = int(os.environ.get("PYRO_API_ID", "0"))
API_HASH     = os.environ.get("PYRO_API_HASH", "")

LLS_BASE     = "https://www.lawctopuslawschool.com"
DL_DIR       = Path("/tmp/downloads")
HTML_DIR     = Path("/tmp/html_exports")
DL_DIR.mkdir(exist_ok=True)
HTML_DIR.mkdir(exist_ok=True)

HISTORY_FILE = "/tmp/dl_history.json"
AUTH_ID_FILE = "/tmp/confirmed_auth_id.txt"
WORKDIR      = Path("/tmp")

YT_DLP_BIN = shutil.which("yt-dlp") or "yt-dlp"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Encoding": "gzip, deflate",
}

# ═══════════════════════════════════════════════════════════════════════════════
# AUTH
# ═══════════════════════════════════════════════════════════════════════════════
_auth_id = AUTH_USER_ID

def get_auth_id() -> int:
    global _auth_id
    if os.path.exists(AUTH_ID_FILE):
        try:
            saved = int(Path(AUTH_ID_FILE).read_text().strip())
            if saved: _auth_id = saved
        except Exception: pass
    return _auth_id

def is_authorized(uid: int) -> bool:
    return uid == get_auth_id()

def set_auth_id(uid: int):
    global _auth_id
    _auth_id = uid
    Path(AUTH_ID_FILE).write_text(str(uid))
    log.info(f"Auth → {uid}")

def auth_required(func):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else 0
        if not is_authorized(uid):
            await update.effective_message.reply_text(
                f"⛔ Not authorized.\nYour ID: `{uid}`", parse_mode=ParseMode.MARKDOWN)
            return
        return await func(update, ctx)
    wrapper.__name__ = func.__name__
    return wrapper

# ═══════════════════════════════════════════════════════════════════════════════
# PYROGRAM (large-file upload — up to 2 GB via MTProto)
# ═══════════════════════════════════════════════════════════════════════════════
_pyro_client = None

async def get_pyro():
    global _pyro_client
    if _pyro_client and _pyro_client.is_connected:
        return _pyro_client
    if not API_ID or not API_HASH:
        log.warning("PYRO_API_ID / PYRO_API_HASH not set — Pyrogram disabled")
        return None
    try:
        from pyrogram import Client as PyroClient
        _pyro_client = PyroClient(
            "ultra_pyro",
            api_id=API_ID, api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            no_updates=True,
            workdir=str(WORKDIR),
        )
        await _pyro_client.start()
        log.info("Pyrogram connected — 2 GB upload support active")
        return _pyro_client
    except Exception as e:
        log.warning(f"Pyrogram unavailable: {e} — falling back to 50 MB Bot API")
        _pyro_client = None
        return None

MAX_BOT_API = 49 * 1024 * 1024  # 49 MB safe threshold

async def upload_file(ctx, chat_id: int, filepath: Path, caption: str = "",
                      status_msg=None) -> bool:
    """Upload any file. Pyrogram MTProto used when available; Bot API as fallback."""
    size = filepath.stat().st_size
    is_vid = filepath.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".avi"}
    fname  = filepath.name
    try:
        pc = await get_pyro()
        if pc:
            _last = [0.0]; _t0 = [time.monotonic()]

            async def _pyro_prog(current, total):
                now = time.monotonic()
                if now - _last[0] < 2.5: return
                _last[0] = now
                if not status_msg: return
                pct     = current / total * 100 if total else 0
                elapsed = max(now - _t0[0], 0.001)
                speed   = current / elapsed
                await safe_edit(
                    status_msg,
                    f"⬆️ *Uploading…* `{fname[:40]}`\n"
                    f"`{pbar(pct)}` *{pct:.1f}%*\n"
                    f"📦 {fmt_size(current)} / {fmt_size(total)}\n"
                    f"⚡ {fmt_speed(speed)}",
                    parse_mode=ParseMode.MARKDOWN)

            if status_msg:
                await safe_edit(status_msg,
                    f"⬆️ *Uploading…* `{fname[:40]}`\n"
                    f"`{pbar(0)}` *0%*\n📦 0 B / {fmt_size(size)}",
                    parse_mode=ParseMode.MARKDOWN)

            if is_vid:
                await pc.send_video(chat_id, str(filepath), caption=caption,
                                    supports_streaming=True, progress=_pyro_prog)
            else:
                await pc.send_document(chat_id, str(filepath), caption=caption,
                                       progress=_pyro_prog)
            return True

        else:
            if size > MAX_BOT_API:
                if status_msg:
                    await safe_edit(status_msg,
                        f"❌ File is {fmt_size(size)} — Pyrogram unavailable.")
                return False
            upload_state = {"uploaded": 0, "total": size, "speed": 0}
            if status_msg:
                await safe_edit(status_msg,
                    f"⬆️ *Uploading…*\n"
                    f"`{pbar(0)}` *0%*\n📦 0 B / {fmt_size(size)}",
                    parse_mode=ParseMode.MARKDOWN)
            updater = asyncio.ensure_future(
                _upload_progress_loop(status_msg, upload_state, fname)) if status_msg else None
            pf = ProgressFile(str(filepath), upload_state)
            try:
                if is_vid:
                    await ctx.bot.send_video(
                        chat_id=chat_id, video=pf, caption=caption,
                        supports_streaming=True, parse_mode=ParseMode.MARKDOWN,
                        write_timeout=600, read_timeout=600, connect_timeout=30)
                else:
                    await ctx.bot.send_document(
                        chat_id=chat_id, document=pf, caption=caption,
                        parse_mode=ParseMode.MARKDOWN,
                        write_timeout=600, read_timeout=600, connect_timeout=30)
            finally:
                pf.close()
                if updater: updater.cancel()
            return True
    except Exception as e:
        log.error(f"Upload failed: {e}")
        if status_msg:
            await safe_edit(status_msg, f"❌ Upload failed:\n`{str(e)[:200]}`",
                            parse_mode=ParseMode.MARKDOWN)
        return False

async def _upload_progress_loop(msg, state: dict, fname: str):
    t0 = time.monotonic()
    while True:
        await asyncio.sleep(2)
        uploaded = state.get("uploaded", 0)
        total    = state.get("total", 1) or 1
        elapsed  = max(time.monotonic() - t0, 0.001)
        speed    = uploaded / elapsed
        pct      = min(uploaded / total * 100, 99)
        eta      = int((total - uploaded) / speed) if speed > 0 else 0
        await safe_edit(
            msg,
            f"⬆️ *Uploading…* `{fname[:40]}`\n"
            f"`{pbar(pct)}` *{pct:.1f}%*\n"
            f"📦 {fmt_size(uploaded)} / {fmt_size(total)}\n"
            f"⚡ {fmt_speed(speed)}  ⏱ ETA: {fmt_eta(eta)}",
            parse_mode=ParseMode.MARKDOWN,
        )

# ═══════════════════════════════════════════════════════════════════════════════
# PROGRESS FILE WRAPPER
# ═══════════════════════════════════════════════════════════════════════════════
class ProgressFile:
    """File-like wrapper that tracks upload progress.
    Must have name/seek/tell so python-telegram-bot can set Content-Type
    and retry on transient errors without corrupting progress state.
    """
    def __init__(self, path: str, state: dict):
        self._f = open(path, "rb")
        self._state = state
        self._state["uploaded"] = 0
        self.name = os.path.basename(path)   # PTB uses this for Content-Type

    def read(self, n=-1):
        chunk = self._f.read(n)
        self._state["uploaded"] += len(chunk)
        return chunk

    def seek(self, pos, whence=0):
        result = self._f.seek(pos, whence)
        # Reset counter on rewind so progress stays accurate after PTB retries
        if pos == 0 and whence == 0:
            self._state["uploaded"] = 0
        return result

    def tell(self):
        return self._f.tell()

    def __len__(self):
        pos = self._f.tell()
        self._f.seek(0, 2)
        size = self._f.tell()
        self._f.seek(pos)
        return size

    def close(self):
        try: self._f.close()
        except Exception: pass

    def __enter__(self): return self
    def __exit__(self, *a): self.close()

# ═══════════════════════════════════════════════════════════════════════════════
# HISTORY
# ═══════════════════════════════════════════════════════════════════════════════
download_history: list = []

def load_history():
    global download_history
    try: download_history = json.loads(Path(HISTORY_FILE).read_text())
    except: download_history = []

def save_history():
    try: Path(HISTORY_FILE).write_text(json.dumps(download_history[-50:]))
    except: pass

def add_history(title, url, size, quality):
    download_history.append({
        "title": title[:80], "url": url, "size": size, "quality": quality,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    save_history()

# ═══════════════════════════════════════════════════════════════════════════════
# FORMAT HELPERS
# ═══════════════════════════════════════════════════════════════════════════════
def fmt_size(b: int) -> str:
    if b >= 1_073_741_824: return f"{b/1_073_741_824:.2f} GB"
    if b >= 1_048_576:     return f"{b/1_048_576:.1f} MB"
    if b >= 1024:          return f"{b/1024:.0f} KB"
    return f"{b} B"

def fmt_dur(s) -> str:
    if not s: return ""
    h, r = divmod(int(s), 3600); m, sec = divmod(r, 60)
    return f"{h}:{m:02}:{sec:02}" if h else f"{m}:{sec:02}"

def fmt_speed(bps: float) -> str:
    if bps >= 1_048_576: return f"{bps/1_048_576:.1f} MB/s"
    if bps >= 1024:      return f"{bps/1024:.0f} KB/s"
    return f"{max(0,bps):.0f} B/s"

def fmt_eta(secs) -> str:
    if not secs or secs <= 0: return "?"
    m, s = divmod(int(secs), 60)
    return f"{m}m {s}s" if m else f"{s}s"

def pbar(pct: float, w: int = 14) -> str:
    f = int(w * pct / 100)
    return "▓" * f + "░" * (w - f)

def trunc(text: str, n: int = 48) -> str:
    text = (text or "").strip()
    return text[:n] + "…" if len(text) > n else text

# ═══════════════════════════════════════════════════════════════════════════════
# SAFE EDIT
# ═══════════════════════════════════════════════════════════════════════════════
async def safe_edit(msg, text: str, **kwargs):
    try:
        await msg.edit_text(text, **kwargs)
    except RetryAfter as e:
        await asyncio.sleep(e.retry_after + 1)
        try: await msg.edit_text(text, **kwargs)
        except Exception: pass
    except BadRequest as e:
        if "message is not modified" not in str(e).lower():
            log.debug(f"safe_edit: {e}")
    except Exception as e:
        log.debug(f"safe_edit: {e}")

# ═══════════════════════════════════════════════════════════════════════════════
# FAST DOWNLOADER (2 MB chunks, optimized httpx)
# ═══════════════════════════════════════════════════════════════════════════════
CHUNK_SIZE = 2 * 1024 * 1024  # 2 MB

async def download_file_fast(url: str, dest: Path, progress_cb=None, uid: int = 0,
                             cancel_flags: dict = None, pause_flags: dict = None,
                             referer: str = ""
                             ) -> Tuple[Optional[Path], Optional[str]]:
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    try:
        async with httpx.AsyncClient(
            headers=hdrs, follow_redirects=True,
            timeout=httpx.Timeout(connect=15, read=120, write=60, pool=15),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        ) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length", 0))
                done = 0; t0 = time.time(); last_cb = 0.0
                async with aiofiles.open(dest, "wb") as fh:
                    async for chunk in resp.aiter_bytes(CHUNK_SIZE):
                        if uid and cancel_flags and cancel_flags.get(uid):
                            raise asyncio.CancelledError("Stopped")
                        while uid and pause_flags and pause_flags.get(uid):
                            await asyncio.sleep(0.5)
                            if cancel_flags and cancel_flags.get(uid):
                                raise asyncio.CancelledError("Stopped")
                        await fh.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if progress_cb and (now - last_cb) > 1.0:
                            last_cb = now
                            elapsed = max(now - t0, 0.001)
                            speed = done / elapsed
                            pct = (done / total * 100) if total else 0
                            eta = int((total - done) / speed) if speed > 0 and total > done else 0
                            await progress_cb(pct, done, total, speed, eta)
        return dest, None
    except asyncio.CancelledError:
        dest.unlink(missing_ok=True); return None, "Stopped"
    except Exception as e:
        return None, str(e)

# ═══════════════════════════════════════════════════════════════════════════════
# LAWCTOPUS API
# ═══════════════════════════════════════════════════════════════════════════════
def lls_api(path: str, params: dict = None) -> Optional[dict]:
    try:
        r = requests.get(f"{LLS_BASE}/wp-json{path}", headers=HEADERS,
                         params=params, timeout=20)
        if r.status_code == 200: return r.json()
    except Exception as e:
        log.error(f"LLS API {path}: {e}")
    return None

def fetch_all_courses() -> List[Dict]:
    data = lls_api("/custom/v1/get-courses")
    if not data or data.get("status") != 1: return []
    out = []
    for c in data.get("data", []):
        title = (c.get("course_title") or "").strip()
        cid   = str(c.get("_ID", ""))
        if title and cid:
            out.append({
                "id": cid, "title": title,
                "duration": c.get("course_duration", ""),
                "fee": c.get("course_fee", ""),
                "rating": c.get("course_rating", ""),
                "enrolled": c.get("enrollments", ""),
                "link": c.get("learndash_course_link", ""),
            })
    return out

def fetch_course_detail(course_id: str) -> Tuple[Dict, Dict, List[Dict]]:
    data = lls_api("/custom/v1/get-single-courses", {"course_id": course_id})
    if not data or data.get("status") != 1:
        return {}, {}, []
    d = data.get("data", {})
    info = {
        "title":       d.get("course_title", ""),
        "description": (d.get("course_description") or "").strip(),
        "duration":    d.get("course_duration", ""),
        "fee":         d.get("course_fee", ""),
        "link":        d.get("learndash_course_link", ""),
        "enrolled":    d.get("enrollments", ""),
    }
    modules = []
    for lesson in d.get("lessons", []):
        l_title = (lesson.get("post_title") or "").strip()
        if not l_title: continue
        topics = []
        for t in lesson.get("topics", []):
            t_title = (t.get("post_title") or "").strip()
            if not t_title: continue
            content   = t.get("post_content", "") or ""
            permalink = t.get("permalink", "")
            if not content or len(content.strip()) < 50:
                if permalink:
                    content = f"<!--SCRAPE:{permalink}-->"
            topics.append({
                "id": str(t.get("ID", "")), "title": t_title,
                "content": content, "permalink": permalink,
            })
        modules.append({"id": str(lesson.get("ID", "")), "title": l_title, "topics": topics})
    return {}, info, modules

# ═══════════════════════════════════════════════════════════════════════════════
# MEDIA EXTRACTION
# ═══════════════════════════════════════════════════════════════════════════════
def _extract_media(content: str, topic_title: str = "") -> List[Dict]:
    media: List[Dict] = []
    for m in re.finditer(r'iframe[^>]+src=["\']([^"\']*(?:mediadelivery|bunny)[^"\']*)["\']', content):
        url = m.group(1).strip()
        media.append({"type": "video_link", "url": url, "name": f"Video: {topic_title}", "embed": url})
    for m in re.finditer(r'iframe[^>]+src=["\']([^"\']*player\.vimeo\.com[^"\']*)["\']', content):
        url = m.group(1).strip()
        media.append({"type": "vimeo", "url": url, "name": f"Vimeo: {topic_title}", "embed": url})
    for m in re.finditer(r'iframe[^>]+src=["\']([^"\']*(?:youtube\.com/embed|youtu\.be)[^"\']*)["\']', content):
        url = m.group(1).strip()
        media.append({"type": "youtube", "url": url, "name": f"YouTube: {topic_title}", "embed": url})
    for m in re.finditer(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', content, re.I):
        url = m.group(1)
        if url.startswith("//"): url = "https:" + url
        elif url.startswith("/"): url = LLS_BASE + url
        if not url.startswith("http"): continue
        fname = url.split("/")[-1].split("?")[0]
        media.append({"type": "pdf", "url": url, "name": fname or f"{topic_title}.pdf"})
    for m in re.finditer(r'(https://[^"\'<>\s]+/wp-content/uploads/[^"\'<>\s]+\.pdf)', content, re.I):
        url = m.group(1)
        media.append({"type": "pdf", "url": url, "name": url.split("/")[-1].split("?")[0]})
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*download[^>]*>|<a[^>]*download[^>]*href=["\']([^"\']+)["\']', content, re.I):
        url = (m.group(1) or m.group(2) or "").strip()
        if not url: continue
        if url.startswith("//"): url = "https:" + url
        elif url.startswith("/"): url = LLS_BASE + url
        if not url.startswith("http"): continue
        ext = url.split("?")[0].rsplit(".", 1)[-1].lower()
        ftype = "pdf" if ext == "pdf" else "mp4" if ext in ("mp4","webm","mkv") else None
        if ftype:
            media.append({"type": ftype, "url": url, "name": url.split("/")[-1].split("?")[0]})
    for m in re.finditer(r'href=["\']([^"\']+\.mp4[^"\']*)["\']', content, re.I):
        url = m.group(1)
        if url.startswith("//"): url = "https:" + url
        elif url.startswith("/"): url = LLS_BASE + url
        media.append({"type": "mp4", "url": url, "name": url.split("/")[-1].split("?")[0]})
    for m in re.finditer(r'"(https://[^"]+\.b-cdn\.net/[^"]+\.mp4)"', content):
        url = m.group(1)
        media.append({"type": "mp4", "url": url, "name": url.split("/")[-1].split("?")[0]})
    seen: set = set()
    return [x for x in media if not (x["url"] in seen or seen.add(x["url"]))]

async def scrape_topic_page(permalink: str) -> str:
    if not permalink: return ""
    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True,
                                     timeout=httpx.Timeout(connect=15, read=30)) as client:
            r = await client.get(permalink)
            r.raise_for_status()
            html = r.text
        for pattern in [
            r'<div[^>]*class=["\'][^"\']*learndash-lesson-content[^"\']*["\'][^>]*>(.*?)</div>\s*</div>',
            r'<div[^>]*class=["\'][^"\']*entry-content[^"\']*["\'][^>]*>(.*?)</div>',
            r'<main[^>]*>(.*?)</main>',
        ]:
            m2 = re.search(pattern, html, re.I | re.DOTALL)
            if m2 and len(m2.group(1).strip()) > 100:
                return m2.group(1)
        return html
    except Exception as e:
        log.error(f"Scrape failed {permalink}: {e}")
        return ""

async def extract_media_for_topic(topic: Dict) -> List[Dict]:
    content   = topic.get("content", "")
    title     = topic.get("title", "Topic")
    permalink = topic.get("permalink", "")
    if f"<!--SCRAPE:{permalink}-->" in content or not content or len(content.strip()) < 50:
        if permalink:
            scraped = await scrape_topic_page(permalink)
            if scraped:
                content = scraped
                topic["content"] = content
    return _extract_media(content, title)

# ═══════════════════════════════════════════════════════════════════════════════
# VIDEO RESOLVER (yt-dlp for embed URLs)
# ═══════════════════════════════════════════════════════════════════════════════
async def resolve_video_url(embed_url: str) -> Tuple[Optional[str], str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            YT_DLP_BIN, "--no-playlist", "-j",
            "--no-warnings", "--no-check-certificates", embed_url,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
        except asyncio.TimeoutError:
            try: proc.kill()
            except: pass
            stdout = b""
        if stdout.strip():
            info = json.loads(stdout.decode())
            title = re.sub(r'\.mp4$', '', info.get("title", "video"), flags=re.I).strip()
            return embed_url, title
    except Exception: pass
    return None, "video"

def _do_ytdlp_to_file(embed_url: str, out_dir: str, prog_obj, quality: str = "best"):
    os.makedirs(out_dir, exist_ok=True)
    if quality and quality not in ("best", ""):
        fmt = f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/best[height<={quality}]/best"
    else:
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    opts = {
        "outtmpl": os.path.join(out_dir, "%(title)s.%(ext)s"),
        "format": fmt,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "concurrent_fragment_downloads": 16,
        "http_chunk_size": 10 * 1024 * 1024,
        "retries": 10, "fragment_retries": 10,
        "socket_timeout": 30,
        "quiet": True, "no_warnings": True, "noprogress": True,
        "geo_bypass": True,
        "progress_hooks": [prog_obj.hook],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info  = ydl.extract_info(embed_url, download=True)
        fname = ydl.prepare_filename(info)
        if not fname.endswith(".mp4"):
            fname = os.path.splitext(fname)[0] + ".mp4"
        title = info.get("title", "video")
        return fname, title

# ═══════════════════════════════════════════════════════════════════════════════
# STATE
# ═══════════════════════════════════════════════════════════════════════════════
_pending_url: Dict[int, str]  = {}
_user_state:  Dict[int, dict] = {}
_active_dl:   Dict[int, dict] = {}
lls_state:    Dict[int, dict] = {}
tls_state:    Dict[int, dict] = {}
search_mode:  Dict[int, bool] = {}
cancel_flags: Dict[int, bool] = {}
pause_flags:  Dict[int, bool] = {}

# ═══════════════════════════════════════════════════════════════════════════════
# THE LEGAL SCHOOL (thelegalschool.in) — scraper for /change
# ═══════════════════════════════════════════════════════════════════════════════
TLS_BASE = "https://thelegalschool.in"
_SKIP_PATHS = {"/policy", "/terms-conditions", "/thank-you", "/thank-you-webinar",
               "/components", "/webinar", "/success-stories", "/sitemap.xml", "/"}
_SKIP_PREFIXES = ("/blog",)

def tls_sitemap_courses() -> List[Dict]:
    try:
        r = requests.get(f"{TLS_BASE}/sitemap.xml", headers=HEADERS, timeout=15)
        raw_urls = re.findall(r"<loc>(https://thelegalschool\.in[^<]+)</loc>", r.text)
        courses = []
        seen = set()
        for u in raw_urls:
            path = u.replace(TLS_BASE, "").rstrip("/") or "/"
            if path in _SKIP_PATHS: continue
            if any(path.startswith(p) for p in _SKIP_PREFIXES): continue
            if path in seen: continue
            seen.add(path)
            title = path.strip("/").replace("-", " ").replace("/", " — ").title()
            courses.append({"slug": path.strip("/"), "url": u, "title": title})
        return courses
    except Exception as e:
        log.error(f"TLS sitemap: {e}")
        return []

async def tls_scrape_folders(url: str) -> List[Dict]:
    _SKIP_WORDS = {"who is", "career", "recognised", "about", "faq", "testimonial",
                   "become a", "bonus", "start your", "join", "enroll", "contact"}
    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True,
                                     timeout=httpx.Timeout(connect=15, read=30)) as client:
            r = await client.get(url)
            html = r.text
        headings = re.findall(r"<h[23][^>]*>([^<]{3,120})</h[23]>", html, re.I)
        seen: set = set()
        folders: List[Dict] = []
        for h in headings:
            h = h.strip()
            if not h or h in seen: continue
            if any(sw in h.lower() for sw in _SKIP_WORDS): continue
            if len(h) < 4: continue
            seen.add(h)
            folders.append({"name": h, "url": url})
        return folders if folders else [{"name": "Course Content", "url": url}]
    except Exception as e:
        log.error(f"TLS folders {url}: {e}")
        return [{"name": "Course Content", "url": url}]

async def tls_scrape_materials(url: str) -> List[Dict]:
    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True,
                                     timeout=httpx.Timeout(connect=15, read=30)) as client:
            r = await client.get(url)
            html = r.text
        materials: List[Dict] = []
        seen: set = set()

        def _add(item: Dict):
            if item["url"] not in seen:
                seen.add(item["url"])
                materials.append(item)

        for m in re.finditer(r'href=["\']([^"\']+\.pdf[^"\']*)["\']', html, re.I):
            u = m.group(1)
            if u.startswith("//"): u = "https:" + u
            elif u.startswith("/"): u = TLS_BASE + u
            name = u.split("/")[-1].split("?")[0] or "Document.pdf"
            _add({"type": "pdf", "name": name, "url": u})

        for m in re.finditer(r'<iframe[^>]*src=["\'](\s*https?://[^"\']+)["\']', html, re.I):
            u = m.group(1).strip()
            if any(p in u for p in ("youtube", "vimeo", "mediadelivery", "bunny", "loom")):
                _add({"type": "video", "name": f"Video ({u.split('/')[2]})", "url": u})

        for m in re.finditer(r'href=["\']([^"\']+\.mp4[^"\']*)["\']', html, re.I):
            u = m.group(1)
            if u.startswith("//"): u = "https:" + u
            _add({"type": "video", "name": u.split("/")[-1].split("?")[0] or "video.mp4", "url": u})

        for m in re.finditer(r'"(https?://[^"]+(?:\.mp4|\.pdf))"', html):
            u = m.group(1)
            ext = ".pdf" if u.endswith(".pdf") else ".mp4"
            t = "pdf" if ext == ".pdf" else "video"
            _add({"type": t, "name": u.split("/")[-1].split("?")[0], "url": u})

        return materials
    except Exception as e:
        return []

# ═══════════════════════════════════════════════════════════════════════════════
# KEYBOARDS
# ═══════════════════════════════════════════════════════════════════════════════
def main_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 Download Video",    callback_data="menu_dl"),
         InlineKeyboardButton("🎵 Audio Only",        callback_data="menu_audio")],
        [InlineKeyboardButton("📚 HTML Library",      callback_data="menu_gen"),
         InlineKeyboardButton("🔍 Video Info",        callback_data="menu_info")],
        [InlineKeyboardButton("📋 History",           callback_data="menu_hist"),
         InlineKeyboardButton("📊 Stats",             callback_data="menu_stats")],
        [InlineKeyboardButton("🎓 Courses (/extract)", callback_data="ext_browse")],
        [InlineKeyboardButton("❓ Help",              callback_data="menu_help")],
    ])

def quality_kb(audio_only=False):
    if audio_only:
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("🎵 MP3 — 320 kbps ★", callback_data="q_audio_320")],
            [InlineKeyboardButton("🎵 MP3 — 192 kbps",   callback_data="q_audio_192")],
            [InlineKeyboardButton("🎵 MP3 — 128 kbps",   callback_data="q_audio_128")],
            [InlineKeyboardButton("🎶 OGG Opus",          callback_data="q_ogg")],
            [InlineKeyboardButton("❌ Cancel",             callback_data="q_cancel")],
        ])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌟 Best Available", callback_data="q_best")],
        [InlineKeyboardButton("🎬 4K / 2160p",     callback_data="q_2160"),
         InlineKeyboardButton("🖥️ 1080p HD",       callback_data="q_1080")],
        [InlineKeyboardButton("📺 720p",           callback_data="q_720"),
         InlineKeyboardButton("📱 480p",           callback_data="q_480")],
        [InlineKeyboardButton("📱 360p",           callback_data="q_360"),
         InlineKeyboardButton("📱 240p",           callback_data="q_240")],
        [InlineKeyboardButton("🎵 Audio MP3 320k", callback_data="q_audio_320")],
        [InlineKeyboardButton("❌ Cancel",          callback_data="q_cancel")],
    ])

def _course_quality_kb(cidx: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌟 Best Quality",  callback_data=f"ext_fullq_{cidx}_best")],
        [InlineKeyboardButton("🖥️ 1080p HD",      callback_data=f"ext_fullq_{cidx}_1080"),
         InlineKeyboardButton("📺 720p",           callback_data=f"ext_fullq_{cidx}_720")],
        [InlineKeyboardButton("📱 480p",           callback_data=f"ext_fullq_{cidx}_480"),
         InlineKeyboardButton("📱 360p",           callback_data=f"ext_fullq_{cidx}_360")],
        [InlineKeyboardButton("« Back",            callback_data=f"ext_c_{cidx}")],
    ])

def lls_courses_kb(courses: List[Dict], page: int = 0, page_size: int = 10,
                   prefix: str = "ext_c_"):
    start = page * page_size
    chunk = courses[start:start + page_size]
    rows = [[InlineKeyboardButton(f"🎓 {trunc(c['title'])}", callback_data=f"{prefix}{start+i}")]
            for i, c in enumerate(chunk)]
    nav = []
    if page > 0: nav.append(InlineKeyboardButton("◀ Prev", callback_data=f"ext_pg_{page-1}"))
    if start + page_size < len(courses): nav.append(InlineKeyboardButton("Next ▶", callback_data=f"ext_pg_{page+1}"))
    if nav: rows.append(nav)
    rows.append([InlineKeyboardButton("🔍 Search", callback_data="ext_search"),
                 InlineKeyboardButton("🔄 Refresh", callback_data="ext_browse")])
    rows.append([InlineKeyboardButton("« Home",    callback_data="menu_back")])
    return InlineKeyboardMarkup(rows)

def home_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎓 Browse Courses", callback_data="ext_browse"),
         InlineKeyboardButton("🔍 Search",         callback_data="ext_search")],
        [InlineKeyboardButton("« Home",            callback_data="menu_back")],
    ])

# ═══════════════════════════════════════════════════════════════════════════════
# COMMANDS: /start  /help  /status  /history  /stats
# ═══════════════════════════════════════════════════════════════════════════════
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else 0
    if not is_authorized(uid):
        if get_auth_id() == 0:
            set_auth_id(uid)
        else:
            await update.message.reply_text(
                f"⛔ Not authorized.\nYour ID: `{uid}`", parse_mode=ParseMode.MARKDOWN)
            return
    await update.message.reply_text(
        "┌────────────────────────────────────┐\n"
        "│  🚀  *ULTRA MEDIA + COURSE BOT*     │\n"
        "│  _Download · Extract · Export_      │\n"
        "└────────────────────────────────────┘\n\n"
        "👋 *Welcome, Boss!*\n\n"
        "🎬 Paste any URL → download video/audio\n"
        "🎓 /extract → browse & extract full courses\n"
        "📚 /combine → build offline HTML library\n"
        "📋 /history · 📊 /stats · ❓ /help",
        parse_mode=ParseMode.MARKDOWN, reply_markup=main_menu_kb())

@auth_required
async def cmd_change(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = await update.message.reply_text("⏳ Loading courses from The Legal School…")
    courses = await asyncio.get_event_loop().run_in_executor(None, tls_sitemap_courses)
    if not courses:
        await safe_edit(msg, "❌ Could not load course list. Try again later."); return
    tls_state.setdefault(uid, {})["courses"] = courses
    await safe_edit(
        msg,
        f"🏛️ *The Legal School*\n_{len(courses)} courses found_\n\nSelect a course:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_tls_courses_kb(courses))

def _tls_courses_kb(courses: List[Dict]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(f"📚 {c['title'][:50]}", callback_data=f"tls_c_{i}")]
            for i, c in enumerate(courses[:20])]
    rows.append([InlineKeyboardButton("« Home", callback_data="menu_back")])
    return InlineKeyboardMarkup(rows)

@auth_required
async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *COMMANDS*\n\n"
        "*Media Downloads:*\n"
        "• Paste any URL → choose quality\n"
        "• /download \\<url\\> • /audio \\<url\\> • /info \\<url\\>\n\n"
        "*Course Tools:*\n"
        "• /extract — browse & extract full courses\n"
        "• /combine — offline HTML \\(all courses\\)\n"
        "• /search — search courses\n"
        "• /stop • /pause • /resume\n\n"
        "*Utils:*\n"
        "• /history • /stats • /status • /generate",
        parse_mode=ParseMode.MARKDOWN_V2)

@auth_required
async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    me = await ctx.bot.get_me()
    pyro_ok = _pyro_client and _pyro_client.is_connected
    await update.message.reply_text(
        f"⚙️ *BOT STATUS*\n\n"
        f"🟢 Online\n"
        f"🤖 @{me.username}\n"
        f"📡 Pyrogram: {'🟢 2 GB' if pyro_ok else '🔴 50 MB limit'}\n"
        f"⬇️ Active: `{len(_active_dl)}`\n"
        f"✅ Total: `{len(download_history)}`\n"
        f"🆔 Your ID: `{update.effective_user.id}`",
        parse_mode=ParseMode.MARKDOWN)

@auth_required
async def cmd_history(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not download_history:
        await update.message.reply_text("📭 No downloads yet."); return
    lines = ["📋 *LAST DOWNLOADS*\n"]
    for i, h in enumerate(reversed(download_history[-10:]), 1):
        lines.append(f"*{i}.* `{h['title'][:45]}`\n"
                     f"    📦 {fmt_size(h.get('size',0))} · {h.get('quality','?')} · {h.get('time','?')}\n")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)

@auth_required
async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tb     = sum(h.get("size", 0) for h in download_history)
    videos = sum(1 for h in download_history if not str(h.get("quality","")).startswith("audio"))
    await update.message.reply_text(
        f"📈 *STATS*\n\n✅ Total: `{len(download_history)}`\n"
        f"🎬 Videos: `{videos}`\n🎵 Audio: `{len(download_history)-videos}`\n"
        f"📦 Data: `{fmt_size(tb)}`", parse_mode=ParseMode.MARKDOWN)

# ═══════════════════════════════════════════════════════════════════════════════
# COMMANDS: /info  /download  /audio  /generate
# ═══════════════════════════════════════════════════════════════════════════════
def _ytdlp_fetch_info(url: str) -> dict:
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)

@auth_required
async def cmd_info(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    args = ctx.args
    if not args:
        await update.message.reply_text("Usage: `/info <url>`", parse_mode=ParseMode.MARKDOWN); return
    url = args[0]
    m   = await update.message.reply_text("🔍 Fetching info…")
    try:
        info = await asyncio.get_event_loop().run_in_executor(None, lambda: _ytdlp_fetch_info(url))
    except Exception as e:
        await safe_edit(m, f"❌ `{str(e)[:200]}`", parse_mode=ParseMode.MARKDOWN); return
    title    = (info.get("title") or "Unknown")[:80]
    uploader = info.get("uploader") or info.get("channel") or "Unknown"
    heights  = sorted({f.get("height") for f in (info.get("formats") or [])
                       if isinstance(f.get("height"), int)}, reverse=True)
    quals    = " · ".join(f"{h}p" for h in heights[:6]) or "Unknown"
    await safe_edit(m,
        f"🎬 *{title}*\n\n🌐 {info.get('extractor_key','?')}\n"
        f"👤 {uploader}\n⏱ {fmt_dur(info.get('duration') or 0) or 'N/A'}\n"
        f"🎯 {quals}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⬇️ Download Now", callback_data=f"dl_url:{url[:200]}")
        ]]))

@auth_required
async def cmd_download(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args: await _ask_quality(update, ctx.args[0])
    else:
        _user_state[update.effective_chat.id] = {"waiting": "url_for_upload"}
        await update.message.reply_text("📥 Send me the URL:")

@auth_required
async def cmd_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args:
        _pending_url[update.effective_chat.id] = ctx.args[0]
        await update.message.reply_text("🎵 Choose audio quality:", reply_markup=quality_kb(True))
    else:
        _user_state[update.effective_chat.id] = {"waiting": "url_for_audio"}
        await update.message.reply_text("🎵 Send me the URL:")

@auth_required
async def cmd_generate(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    _user_state[update.effective_chat.id] = {"waiting": "group_for_generate"}
    await update.message.reply_text(
        "📚 Send group ID, @username, or forward a message from the group.")

# ═══════════════════════════════════════════════════════════════════════════════
# /extract  (Lawctopus course extraction)
# ═══════════════════════════════════════════════════════════════════════════════
@auth_required
async def cmd_extract(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    m = await update.message.reply_text("📚 Loading courses…")
    courses = await asyncio.get_event_loop().run_in_executor(None, fetch_all_courses)
    if not courses:
        await safe_edit(m, "❌ Could not load courses. Check connection."); return
    lls_state.setdefault(uid, {})["ext_courses"] = courses
    lls_state[uid]["ext_page"] = 0
    await safe_edit(m,
        f"🎓 *Course Library*\n{len(courses)} courses available\n\nSelect a course to extract:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=lls_courses_kb(courses, 0))

@auth_required
async def cmd_search(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if ctx.args:
        q = " ".join(ctx.args).lower()
        courses = lls_state.get(uid, {}).get("ext_courses")
        if not courses:
            courses = await asyncio.get_event_loop().run_in_executor(None, fetch_all_courses)
            lls_state.setdefault(uid, {})["ext_courses"] = courses
        results = [c for c in courses if q in c["title"].lower()]
        if not results:
            await update.message.reply_text(f"❌ No courses found for: `{q}`",
                                            parse_mode=ParseMode.MARKDOWN); return
        await update.message.reply_text(
            f"🔍 *{len(results)} results for* `{q}`:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=lls_courses_kb(results, 0))
    else:
        search_mode[uid] = True
        await update.message.reply_text("🔍 Type a course name to search:")

@auth_required
async def cmd_combine(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    prog = await update.message.reply_text("⏳ Loading all courses…")
    courses = await asyncio.get_event_loop().run_in_executor(None, fetch_all_courses)
    if not courses:
        await safe_edit(prog, "❌ Could not load courses."); return
    await safe_edit(prog, f"📚 Fetching details for {len(courses)} courses…")
    all_data = []
    for i, course in enumerate(courses):
        await safe_edit(prog, f"📚 Loading course {i+1}/{len(courses)}: `{trunc(course['title'], 40)}`",
                        parse_mode=ParseMode.MARKDOWN)
        _, info, modules = await asyncio.get_event_loop().run_in_executor(
            None, fetch_course_detail, course["id"])
        all_data.append({**course, "modules": modules})
    await safe_edit(prog, "⚙️ Generating combined HTML…")
    try:
        from html_gen import generate_combined_html
        html_content = generate_combined_html(all_data)
        html_path = HTML_DIR / "lls_all_courses.html"
        html_path.write_text(html_content, encoding="utf-8")
        await upload_file(ctx, uid, html_path,
            f"📚 *Lawctopus Law School — All Courses*\n{len(courses)} courses · Open in browser!",
            status_msg=prog)
        html_path.unlink(missing_ok=True)
    except Exception as e:
        await safe_edit(prog, f"❌ Failed: {str(e)[:100]}")

@auth_required
async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    cancel_flags[uid] = True
    pause_flags[uid]  = False
    await update.message.reply_text("🛑 Stop signal sent.")

@auth_required
async def cmd_pause(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    pause_flags[uid] = True
    await update.message.reply_text("⏸ Paused. Use /resume to continue.")

@auth_required
async def cmd_resume(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    pause_flags[uid] = False
    await update.message.reply_text("▶️ Resumed.")

# ═══════════════════════════════════════════════════════════════════════════════
# PROGRESS CLASS
# ═══════════════════════════════════════════════════════════════════════════════
class _DLProgress:
    def __init__(self):
        self.downloaded = 0
        self.total = 0
        self.speed = 0
        self._t0 = time.monotonic()

    def hook(self, d):
        if d["status"] == "downloading":
            self.downloaded = d.get("downloaded_bytes", 0)
            self.total      = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            elapsed = max(time.monotonic() - self._t0, 0.001)
            self.speed = self.downloaded / elapsed
        elif d["status"] == "finished":
            self.downloaded = self.total = d.get("total_bytes", self.downloaded)

# ═══════════════════════════════════════════════════════════════════════════════
# QUALITY HELPERS
# ═══════════════════════════════════════════════════════════════════════════════
async def _ask_quality(update: Update, url: str):
    cid = update.effective_chat.id
    _pending_url[cid] = url
    await update.message.reply_text(
        f"Choose quality:\n`{url[:70]}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=quality_kb())

# ═══════════════════════════════════════════════════════════════════════════════
# YT-DLP DOWNLOAD RUNNER
# ═══════════════════════════════════════════════════════════════════════════════
async def _run_ytdlp_download(ctx, chat_id: int, status, url: str, quality: str, label: str):
    is_audio = quality.startswith("audio_") or quality == "ogg"
    out_dir  = f"/tmp/ytdlp_{chat_id}_{int(time.time())}"
    os.makedirs(out_dir, exist_ok=True)
    prog_obj = _DLProgress()

    async def _prog_loop():
        while True:
            await asyncio.sleep(1.5)
            if prog_obj.total > 0:
                pct     = min(prog_obj.downloaded / prog_obj.total * 100, 99)
                speed   = prog_obj.speed
                remaining = max(prog_obj.total - prog_obj.downloaded, 0)
                eta     = int(remaining / speed) if speed > 0 else 0
                await safe_edit(status,
                    f"⬇️ *Downloading — {label}*\n`{url[:50]}`\n\n"
                    f"`{pbar(pct)}` *{pct:.1f}%*\n"
                    f"📦 {fmt_size(prog_obj.downloaded)} / {fmt_size(prog_obj.total)}\n"
                    f"⚡ {fmt_speed(speed)}  ⏱ ETA: {fmt_eta(eta)}",
                    parse_mode=ParseMode.MARKDOWN)

    loop_task = asyncio.ensure_future(_prog_loop())
    try:
        if is_audio:
            fmt = ("bestaudio[ext=m4a]/bestaudio" if quality != "ogg"
                   else "bestaudio[ext=webm]/bestaudio")
            kbps = quality.replace("audio_", "") if quality.startswith("audio_") else "192"
            opts = {
                "outtmpl": os.path.join(out_dir, "%(title)s.%(ext)s"),
                "format": fmt,
                "postprocessors": [{"key": "FFmpegExtractAudio",
                                    "preferredcodec": "mp3" if quality != "ogg" else "vorbis",
                                    "preferredquality": kbps}],
                "quiet": True, "no_warnings": True, "noprogress": True,
                "progress_hooks": [prog_obj.hook],
            }
        else:
            height = quality if quality not in ("best", "") else None
            fmt = (f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}]/best"
                   if height else "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best")
            opts = {
                "outtmpl": os.path.join(out_dir, "%(title)s.%(ext)s"),
                "format": fmt,
                "merge_output_format": "mp4",
                "concurrent_fragment_downloads": 16,
                "http_chunk_size": 10 * 1024 * 1024,
                "retries": 10, "fragment_retries": 10,
                "quiet": True, "no_warnings": True, "noprogress": True,
                "geo_bypass": True,
                "progress_hooks": [prog_obj.hook],
            }

        info_dict = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _run_ydl(opts, url))
        fname    = info_dict["fname"]
        title    = info_dict["title"]
        duration = info_dict.get("duration", 0)

    except Exception as e:
        await safe_edit(status, f"❌ *Download failed:*\n`{str(e)[:250]}`",
                        parse_mode=ParseMode.MARKDOWN)
        _cleanup(out_dir)
        return
    finally:
        # Always stop the download-progress loop regardless of success/error
        if not loop_task.done():
            loop_task.cancel()

    # ── Upload phase ────────────────────────────────────────────────────────────
    fsize   = os.path.getsize(fname)
    caption = (
        f"*{title[:200]}*\n\n📦 {fmt_size(fsize)}"
        + (f"  •  ⏱ {fmt_dur(duration)}" if duration else "")
        + f"  •  🎯 {label}\n_via Ultra Media Bot_"
    )
    upload_state = {"uploaded": 0, "total": fsize}
    await safe_edit(status,
        f"⬆️ *Uploading — {label}*\n`{title[:60]}`\n\n"
        f"`{pbar(0)}` *0%*\n📦 0 B / {fmt_size(fsize)}",
        parse_mode=ParseMode.MARKDOWN)

    upload_updater = asyncio.ensure_future(_upload_progress_loop(status, upload_state, title[:40]))
    pf = ProgressFile(fname, upload_state)
    try:
        if fsize > MAX_BOT_API:
            upload_updater.cancel()
            pc = await get_pyro()
            if pc:
                _ul_last = [0.0]
                _ul_t0   = [time.monotonic()]
                async def _pyro_ul_prog(current, total):
                    now = time.monotonic()
                    if now - _ul_last[0] < 2.0: return
                    _ul_last[0] = now
                    pct   = current / total * 100 if total else 0
                    speed = current / max(now - _ul_t0[0], 0.001)
                    eta   = int((total - current) / speed) if speed > 0 else 0
                    await safe_edit(status,
                        f"⬆️ *Uploading via MTProto — {label}*\n`{title[:55]}`\n\n"
                        f"`{pbar(pct)}` *{pct:.1f}%*\n"
                        f"📦 {fmt_size(current)} / {fmt_size(total)}\n"
                        f"⚡ {fmt_speed(speed)}  ⏱ ETA: {fmt_eta(eta)}",
                        parse_mode=ParseMode.MARKDOWN)
                await safe_edit(status,
                    f"⬆️ *Uploading via MTProto — {label}*\n"
                    f"`{title[:60]}`\n\n`{pbar(0)}` *0%*\n📦 0 B / {fmt_size(fsize)}",
                    parse_mode=ParseMode.MARKDOWN)
                if is_audio:
                    await pc.send_audio(chat_id, fname, caption=caption,
                                        progress=_pyro_ul_prog)
                else:
                    await pc.send_video(chat_id, fname, caption=caption,
                                        supports_streaming=True,
                                        progress=_pyro_ul_prog)
            else:
                await safe_edit(status,
                    f"❌ File is {fmt_size(fsize)} — exceeds 50 MB and Pyrogram unavailable.\n"
                    "Try a lower quality.", parse_mode=ParseMode.MARKDOWN)
                return
        else:
            if is_audio:
                await ctx.bot.send_audio(chat_id=chat_id, audio=pf, caption=caption,
                                         duration=duration, parse_mode=ParseMode.MARKDOWN,
                                         write_timeout=600, read_timeout=600, connect_timeout=30)
            else:
                await ctx.bot.send_video(chat_id=chat_id, video=pf, caption=caption,
                                         duration=duration, supports_streaming=True,
                                         parse_mode=ParseMode.MARKDOWN,
                                         write_timeout=600, read_timeout=600, connect_timeout=30)
        add_history(title, url, fsize, label)
        await safe_edit(status,
            f"✅ *Done!* `{title[:60]}`\n📦 {fmt_size(fsize)}"
            + (f"  •  ⏱ {fmt_dur(duration)}" if duration else "")
            + f"  •  🎯 {label}", parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        await safe_edit(status, f"❌ *Upload failed:*\n`{str(e)[:250]}`",
                        parse_mode=ParseMode.MARKDOWN)
    finally:
        pf.close()
        upload_updater.cancel()
        _cleanup(out_dir, fname)

def _run_ydl(opts: dict, url: str) -> dict:
    """Run yt-dlp synchronously (called via run_in_executor).
    Scans the output directory for the actual file produced — necessary because
    FFmpegExtractAudio changes the extension AFTER prepare_filename() is called.
    """
    out_dir = os.path.dirname(opts["outtmpl"].split("%(")[0])
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        # Find the largest non-partial file written into out_dir
        files = [
            os.path.join(out_dir, f) for f in os.listdir(out_dir)
            if not f.endswith(".part") and not f.endswith(".ytdl")
            and os.path.isfile(os.path.join(out_dir, f))
        ]
        if files:
            fname = max(files, key=os.path.getsize)
        else:
            fname = ydl.prepare_filename(info)
        return {"fname": fname, "title": info.get("title", "video"),
                "duration": info.get("duration", 0)}

# ═══════════════════════════════════════════════════════════════════════════════
# TEXT + FORWARD HANDLERS
# ═══════════════════════════════════════════════════════════════════════════════
async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else 0
    if not is_authorized(uid): return
    cid  = update.effective_chat.id
    text = (update.message.text or "").strip()
    state = _user_state.get(cid, {})

    if search_mode.get(uid):
        search_mode.pop(uid)
        q = text.lower()
        courses = lls_state.get(uid, {}).get("ext_courses") or []
        if not courses:
            courses = await asyncio.get_event_loop().run_in_executor(None, fetch_all_courses)
            lls_state.setdefault(uid, {})["ext_courses"] = courses
        results = [c for c in courses if q in c["title"].lower()]
        if not results:
            await update.message.reply_text(f"❌ No results for: `{q}`",
                                            parse_mode=ParseMode.MARKDOWN,
                                            reply_markup=home_kb()); return
        await update.message.reply_text(
            f"🔍 *{len(results)} results:*", parse_mode=ParseMode.MARKDOWN,
            reply_markup=lls_courses_kb(results, 0)); return

    if state.get("waiting") == "url_for_upload":
        _user_state.pop(cid, None)
        if text.startswith("http"):
            await _ask_quality(update, text)
        else:
            await update.message.reply_text("❌ That doesn't look like a URL.")
        return

    if state.get("waiting") == "url_for_audio":
        _user_state.pop(cid, None)
        if text.startswith("http"):
            _pending_url[cid] = text
            await update.message.reply_text("🎵 Choose audio quality:", reply_markup=quality_kb(True))
        else:
            await update.message.reply_text("❌ That doesn't look like a URL.")
        return

    if state.get("waiting") == "group_for_generate":
        _user_state.pop(cid, None)
        await _do_generate(update, ctx, text)
        return

    if text.startswith("http"):
        await _ask_quality(update, text)
        return

    await update.message.reply_text("💡 Paste any URL to download, or use the menu:",
                                    reply_markup=main_menu_kb())

async def handle_forward(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else 0
    if not is_authorized(uid): return
    cid   = update.effective_chat.id
    state = _user_state.get(cid, {})
    if state.get("waiting") != "group_for_generate": return
    fwd = update.message.forward_origin
    if fwd and hasattr(fwd, "chat"):
        _user_state.pop(cid, None)
        await _do_generate(update, ctx, fwd.chat.id)

# ═══════════════════════════════════════════════════════════════════════════════
# MASTER CALLBACK
# ═══════════════════════════════════════════════════════════════════════════════
async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cq  = update.callback_query
    uid = cq.from_user.id if cq.from_user else 0
    if not is_authorized(uid):
        await cq.answer("Not authorized.", show_alert=True); return
    await cq.answer()
    d   = cq.data
    cid = cq.message.chat_id

    if d == "menu_back":
        await cq.message.edit_text(
            "🚀 *Ultra Media + Course Bot* — Ready!\nPaste a URL or choose:",
            parse_mode=ParseMode.MARKDOWN, reply_markup=main_menu_kb())
    elif d == "menu_dl":
        _user_state[cid] = {"waiting": "url_for_upload"}
        await cq.message.edit_text("📥 Paste the URL:")
    elif d == "menu_audio":
        _user_state[cid] = {"waiting": "url_for_audio"}
        await cq.message.edit_text("🎵 Paste the URL for audio:")
    elif d == "menu_gen":
        _user_state[cid] = {"waiting": "group_for_generate"}
        await cq.message.edit_text("📚 Send group ID, @username, or forward a message:")
    elif d == "menu_info":
        await cq.message.edit_text("Use /info <url> to preview before downloading.")
    elif d == "menu_hist":
        if not download_history:
            await cq.answer("No downloads yet!", show_alert=True); return
        lines = ["📋 *Last downloads:*\n"]
        for h in reversed(download_history[-5:]):
            lines.append(f"• `{h['title'][:40]}` — {fmt_size(h.get('size',0))}")
        await cq.message.edit_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data="menu_back")]]))
    elif d == "menu_stats":
        tb = sum(h.get("size",0) for h in download_history)
        await cq.message.edit_text(
            f"📈 Downloads: `{len(download_history)}`\n📦 Data: `{fmt_size(tb)}`",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data="menu_back")]]))
    elif d == "menu_help":
        await cq.message.edit_text(
            "❓ Paste any URL → download\n/audio <url> → MP3\n"
            "/extract → courses\n/generate → HTML library",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Back", callback_data="menu_back")]]))
    elif d.startswith("dl_url:"):
        url = d[7:]
        _pending_url[cid] = url
        await cq.message.edit_text(f"Choose quality:\n`{url[:70]}`",
            parse_mode=ParseMode.MARKDOWN, reply_markup=quality_kb())
    elif d == "q_cancel":
        _pending_url.pop(cid, None)
        await cq.message.edit_text("❌ Cancelled.")
    elif d.startswith("q_"):
        quality = d[2:]
        url     = _pending_url.pop(cid, None)
        if not url:
            await cq.message.edit_text("⚠️ Session expired. Paste the URL again."); return
        labels = {
            "best":"Best Quality","2160":"4K","1080":"1080p HD","720":"720p",
            "480":"480p","360":"360p","240":"240p",
            "audio_320":"MP3 320kbps","audio_192":"MP3 192kbps",
            "audio_128":"MP3 128kbps","ogg":"OGG Opus",
        }
        label  = labels.get(quality, quality)
        status = await cq.message.edit_text(
            f"⬇️ *Downloading — {label}*\n`{url[:60]}`\n\n⏳ Starting…",
            parse_mode=ParseMode.MARKDOWN)
        await _run_ytdlp_download(ctx, cid, status, url, quality, label)

    elif d == "tls_back_courses":
        courses = tls_state.get(uid, {}).get("courses", [])
        if not courses:
            courses = await asyncio.get_event_loop().run_in_executor(None, tls_sitemap_courses)
            tls_state.setdefault(uid, {})["courses"] = courses
        await cq.message.edit_text(
            f"🏛️ *The Legal School*\n_{len(courses)} courses_\n\nSelect a course:",
            parse_mode=ParseMode.MARKDOWN, reply_markup=_tls_courses_kb(courses))

    elif d.startswith("tls_c_"):
        cidx = int(d[6:])
        courses = tls_state.get(uid, {}).get("courses", [])
        if cidx >= len(courses): return
        course = courses[cidx]
        tls_state.setdefault(uid, {})["cur_cidx"] = cidx
        await cq.message.edit_text(
            f"⏳ Loading *{course['title']}*…", parse_mode=ParseMode.MARKDOWN)
        folders = await tls_scrape_folders(course["url"])
        tls_state[uid]["folders"] = folders
        if not folders:
            await cq.message.edit_text("❌ No folders found.", reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("« Back", callback_data="tls_back_courses")]])); return
        rows = [[InlineKeyboardButton(f"📁 {f['name'][:50]}", callback_data=f"tls_f_{i}")]
                for i, f in enumerate(folders[:25])]
        rows.append([InlineKeyboardButton("« Back to Courses", callback_data="tls_back_courses")])
        await cq.message.edit_text(
            f"📚 *{course['title']}*\n_{len(folders)} sections found_\n\nSelect a folder:",
            parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(rows))

    elif d.startswith("tls_f_"):
        fidx = int(d[6:])
        folders = tls_state.get(uid, {}).get("folders", [])
        cidx   = tls_state.get(uid, {}).get("cur_cidx", 0)
        courses = tls_state.get(uid, {}).get("courses", [])
        if fidx >= len(folders): return
        folder = folders[fidx]
        tls_state.setdefault(uid, {})["cur_fidx"] = fidx
        await cq.message.edit_text(
            f"⏳ Loading materials for *{folder['name'][:50]}*…", parse_mode=ParseMode.MARKDOWN)
        materials = await tls_scrape_materials(folder["url"])
        tls_state[uid]["materials"] = materials
        course_title = courses[cidx]["title"] if cidx < len(courses) else "Course"
        if not materials:
            await cq.message.edit_text(
                f"📁 *{folder['name']}*\n📚 _{course_title}_\n\n"
                "ℹ️ No downloadable materials found on this page.",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("« Back to Folders", callback_data=f"tls_c_{cidx}")]])); return
        text = f"📁 *{folder['name']}*\n📚 _{course_title}_\n\n"
        for mat in materials[:15]:
            icon = "📄" if mat["type"] == "pdf" else "🎬" if mat["type"] == "video" else "ℹ️"
            text += f"{icon} `{mat['name'][:55]}`\n"
        dl_rows = []
        for i, mat in enumerate(materials[:10]):
            if mat["type"] in ("pdf", "video"):
                icon = "📥" if mat["type"] == "pdf" else "▶️"
                dl_rows.append([InlineKeyboardButton(
                    f"{icon} {mat['name'][:40]}", callback_data=f"tls_dl_{i}")])
        dl_rows.append([InlineKeyboardButton("« Back to Folders", callback_data=f"tls_c_{cidx}")])
        await cq.message.edit_text(text, parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(dl_rows))

    elif d.startswith("tls_dl_"):
        midx = int(d[7:])
        materials = tls_state.get(uid, {}).get("materials", [])
        if midx >= len(materials): return
        mat = materials[midx]
        fidx = tls_state.get(uid, {}).get("cur_fidx", 0)
        folders = tls_state.get(uid, {}).get("folders", [])
        folder_name = folders[fidx]["name"] if fidx < len(folders) else "Material"
        prog = await cq.message.edit_text(
            f"⬇️ *Downloading…*\n`{mat['name'][:60]}`", parse_mode=ParseMode.MARKDOWN)
        safe_name = re.sub(r"[^\w.\-]", "_", mat["name"])[:60]
        fpath = DL_DIR / safe_name

        async def _tls_prog(pct, done, total, speed, eta):
            await safe_edit(prog,
                f"⬇️ *Downloading…*\n`{safe_name[:45]}`\n"
                f"`{pbar(pct)}` *{pct:.1f}%*\n"
                f"📦 {fmt_size(done)} / {fmt_size(total)}  ⚡ {fmt_speed(speed)}",
                parse_mode=ParseMode.MARKDOWN)

        if mat["type"] == "video" and any(p in mat["url"]
                for p in ("youtube.com", "youtu.be", "vimeo.com")):
            mp4_url, vid_title = await resolve_video_url(mat["url"])
            if not mp4_url:
                await safe_edit(prog, "❌ Could not resolve video."); return
            safe_vtitle = re.sub(r'[^\w]', '_', vid_title)[:50]
            fpath = DL_DIR / f"{safe_vtitle}.mp4"
            path, err = await download_file_fast(mp4_url, fpath, progress_cb=_tls_prog, uid=uid,
                                                 cancel_flags=cancel_flags, pause_flags=pause_flags)
        else:
            path, err = await download_file_fast(mat["url"], fpath, progress_cb=_tls_prog, uid=uid,
                                                 cancel_flags=cancel_flags, pause_flags=pause_flags)
        if err or not path:
            await safe_edit(prog, f"❌ Download failed: {err or 'unknown'}"); return
        cap = f"📁 *{folder_name[:60]}*\n`{mat['name'][:60]}`"
        await upload_file(ctx, uid, path, cap, status_msg=prog)
        path.unlink(missing_ok=True)

    elif d == "ext_browse":
        courses = lls_state.get(uid, {}).get("ext_courses") or []
        if not courses:
            courses = await asyncio.get_event_loop().run_in_executor(None, fetch_all_courses)
            lls_state.setdefault(uid, {})["ext_courses"] = courses
        if not courses:
            await cq.message.edit_text("❌ No courses found."); return
        lls_state[uid]["ext_page"] = 0
        await cq.message.edit_text(
            f"🎓 *Course Library*\n{len(courses)} courses available\n\nSelect a course:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=lls_courses_kb(courses, 0))

    elif d.startswith("ext_pg_"):
        page    = int(d[7:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if not courses: return
        lls_state[uid]["ext_page"] = page
        await cq.message.edit_text(
            f"🎓 *Course Library* — Page {page+1}\n\nSelect a course:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=lls_courses_kb(courses, page))

    elif d == "ext_search":
        search_mode[uid] = True
        await cq.message.edit_text("🔍 Type the course name:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("Cancel", callback_data="ext_search_cancel")
            ]]))

    elif d == "ext_search_cancel":
        search_mode.pop(uid, None)
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        await cq.message.edit_text("Cancelled.",
            reply_markup=lls_courses_kb(courses, 0) if courses else home_kb())

    elif d.startswith("ext_c_"):
        idx     = int(d[6:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if idx >= len(courses): return
        course  = courses[idx]
        lls_state[uid]["ext_cidx"] = idx
        await _show_extract_course(cq, uid, course, idx)

    elif d.startswith("ext_full_"):
        cidx    = int(d[9:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if cidx >= len(courses): return
        course  = courses[cidx]
        await cq.message.edit_text(
            f"🎬 *{trunc(course['title'],60)}*\n\nSelect video quality:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_course_quality_kb(cidx))

    elif d.startswith("ext_html_"):
        cidx    = int(d[9:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if cidx >= len(courses): return
        course  = courses[cidx]
        modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}", [])
        info    = lls_state.get(uid, {}).get(f"ext_info_{cidx}", {})
        prog    = await cq.message.edit_text("⏳ Loading course…")
        if not modules:
            _, info, modules = await asyncio.get_event_loop().run_in_executor(
                None, fetch_course_detail, course["id"])
            lls_state[uid][f"ext_modules_{cidx}"] = modules
            lls_state[uid][f"ext_info_{cidx}"]    = info
        n_tops = sum(len(m.get("topics", [])) for m in modules)
        await safe_edit(prog, f"🔍 Scanning {n_tops} topics for media…")
        for mod in modules:
            for t in mod.get("topics", []):
                await extract_media_for_topic(t)
        await safe_edit(prog, "⚙️ Generating HTML…")
        try:
            from html_gen import generate_course_html
            html_content = generate_course_html(course, modules, info)
            safe_name    = re.sub(r"[^\w\-]", "_", course.get("title", "course"))[:50]
            html_path    = HTML_DIR / f"{safe_name}.html"
            html_path.write_text(html_content, encoding="utf-8")
            await upload_file(ctx, uid, html_path,
                f"📚 *{trunc(course['title'],60)}*\n\nOpen in browser → videos stream live!",
                status_msg=prog)
            html_path.unlink(missing_ok=True)
        except Exception as e:
            await safe_edit(prog, f"❌ HTML failed: {str(e)[:100]}")

    elif d.startswith("ext_mods_"):
        cidx    = int(d[9:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if cidx >= len(courses): return
        course  = courses[cidx]
        modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}")
        if not modules:
            prog = await cq.message.edit_text("⏳ Loading modules…")
            _, info, modules = await asyncio.get_event_loop().run_in_executor(
                None, fetch_course_detail, course["id"])
            lls_state[uid][f"ext_modules_{cidx}"] = modules
            lls_state[uid][f"ext_info_{cidx}"]    = info
        rows = []
        for mi, mod in enumerate(modules):
            ntopics = len(mod.get("topics", []))
            label   = f"📁 {trunc(mod.get('title','Module'), 38)} ({ntopics})"
            rows.append([InlineKeyboardButton(label, callback_data=f"ext_mod_{cidx}_{mi}")])
        rows.append([InlineKeyboardButton("« Back to Course", callback_data=f"ext_c_{cidx}")])
        await cq.message.edit_text(
            f"📚 *{trunc(course['title'],60)}*\n\n"
            f"📁 {len(modules)} modules — pick one to download:",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(rows))

    elif d.startswith("ext_mod_"):
        parts = d[8:].split("_")
        cidx, midx = int(parts[0]), int(parts[1])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}", [])
        if cidx >= len(courses) or midx >= len(modules): return
        course = courses[cidx]; mod = modules[midx]
        ntopics = len(mod.get("topics", []))
        await cq.message.edit_text(
            f"📁 *{trunc(mod.get('title',''),60)}*\n"
            f"🎓 _{trunc(course['title'],50)}_\n\n"
            f"📝 {ntopics} topics\n\nDownload all videos and PDFs in this module?",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"⬇️ Download this module", callback_data=f"ext_moddl_{cidx}_{midx}")],
                [InlineKeyboardButton("« Back to Modules", callback_data=f"ext_mods_{cidx}")],
            ]))

    elif d.startswith("ext_moddl_"):
        parts = d[10:].split("_")
        cidx, midx = int(parts[0]), int(parts[1])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}", [])
        if cidx >= len(courses) or midx >= len(modules): return
        course = courses[cidx]; mod = modules[midx]
        cancel_flags[uid] = False
        pause_flags[uid]  = False
        prog = await cq.message.edit_text(
            f"🚀 *Starting module download…*\n"
            f"📁 `{trunc(mod.get('title',''),55)}`\n\nLoading topics…",
            parse_mode=ParseMode.MARKDOWN)
        asyncio.ensure_future(
            _extract_module(ctx, uid, course, mod, midx, len(modules), prog))

    elif d.startswith("ext_fullq_"):
        parts   = d[10:].split("_")
        cidx, quality = int(parts[0]), parts[1]
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if cidx >= len(courses): return
        course  = courses[cidx]
        cancel_flags[uid] = False
        pause_flags[uid]  = False
        labels = {"best":"Best Quality","1080":"1080p HD","720":"720p","480":"480p","360":"360p"}
        qlabel = labels.get(quality, quality)
        prog = await cq.message.edit_text(
            f"🚀 *Starting extraction…*\n`{trunc(course['title'],60)}`\n\n"
            f"🎬 Quality: *{qlabel}*\n📂 Loading course structure…",
            parse_mode=ParseMode.MARKDOWN)
        asyncio.ensure_future(_extract_full_course(ctx, uid, course, prog, quality))

    elif d.startswith("ext_pdfall_"):
        cidx    = int(d[11:])
        courses = lls_state.get(uid, {}).get("ext_courses", [])
        if cidx >= len(courses): return
        course  = courses[cidx]
        cancel_flags[uid] = False
        pause_flags[uid]  = False
        prog = await cq.message.edit_text(
            f"🔍 *Scanning for PDFs…*\n`{trunc(course['title'],55)}`",
            parse_mode=ParseMode.MARKDOWN)
        asyncio.ensure_future(_download_all_pdfs(ctx, uid, course, cidx, prog))

# ═══════════════════════════════════════════════════════════════════════════════
# EXTRACT COURSE HELPERS
# ═══════════════════════════════════════════════════════════════════════════════
async def _show_extract_course(cq, uid: int, course: dict, cidx: int):
    await cq.message.edit_text("⏳ Loading course structure…")
    _, info, modules = await asyncio.get_event_loop().run_in_executor(
        None, fetch_course_detail, course["id"])
    lls_state[uid][f"ext_modules_{cidx}"] = modules
    lls_state[uid][f"ext_info_{cidx}"]    = info

    meta = []
    if info.get("duration"): meta.append(f"⏱ {info['duration']}")
    if info.get("fee"):      meta.append(f"💰 ₹{info['fee']}")
    if info.get("enrolled"): meta.append(f"👥 {info['enrolled']} enrolled")

    total_topics = sum(len(m.get("topics", [])) for m in modules)
    text = (
        f"🎓 *{trunc(course['title'], 70)}*\n"
        + (" · ".join(meta) + "\n" if meta else "")
        + f"\n📁 {len(modules)} modules · 📝 {total_topics} topics\n\n"
        "Choose an action:"
    )
    await cq.message.edit_text(text, parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⬇️ Extract Full Course",    callback_data=f"ext_full_{cidx}")],
            [InlineKeyboardButton("📄 Download All PDFs",       callback_data=f"ext_pdfall_{cidx}")],
            [InlineKeyboardButton("📁 Browse & Pick a Module", callback_data=f"ext_mods_{cidx}")],
            [InlineKeyboardButton("📄 Export HTML",            callback_data=f"ext_html_{cidx}")],
            [InlineKeyboardButton("« Back to Courses",         callback_data="ext_browse")],
        ]))

async def _extract_module(ctx, uid: int, course: dict, module: dict, mod_idx: int,
                          total_mods: int, prog, quality: str = "best"):
    total_items  = 0
    item_counter = [0]
    vid_done = vid_fail = pdf_done = pdf_fail = 0
    last_edit = [0.0]
    mod_title = trunc(module["title"], 50)

    async def update_prog(extra=""):
        now = time.monotonic()
        if now - last_edit[0] < 2.5: return
        last_edit[0] = now
        await safe_edit(prog,
            f"📁 *Module {mod_idx+1}/{total_mods}:* `{mod_title}`\n"
            f"🎓 _{trunc(course['title'],45)}_\n\n"
            f"📊 {item_counter[0]}/{total_items}  ✅ {vid_done+pdf_done}  ❌ {vid_fail+pdf_fail}\n"
            + (f"\n{extra}" if extra else ""),
            parse_mode=ParseMode.MARKDOWN)

    for t in module.get("topics", []):
        media = await extract_media_for_topic(t)
        total_items += len([m for m in media if m["type"] in
                           ("video_link","youtube","vimeo","mp4","pdf")])

    if total_items == 0:
        await safe_edit(prog,
            f"⚠️ *No downloadable content* in\n`{mod_title}`",
            parse_mode=ParseMode.MARKDOWN); return

    await safe_edit(prog,
        f"🚀 *Downloading {total_items} items from:*\n`{mod_title}`\n\n"
        "Use /stop to cancel · /pause to pause",
        parse_mode=ParseMode.MARKDOWN)

    for t in module.get("topics", []):
        if cancel_flags.get(uid): break
        while pause_flags.get(uid):
            await asyncio.sleep(0.5)
            if cancel_flags.get(uid): break
        if cancel_flags.get(uid): break

        t_title    = trunc(t["title"], 50)
        media_list = await extract_media_for_topic(t)
        cap_base   = (f"📁 *{mod_title}*\n📝 {t_title}\n"
                      f"🎓 _{trunc(course['title'],45)}_")

        for item in media_list:
            if cancel_flags.get(uid): break
            while pause_flags.get(uid):
                await asyncio.sleep(0.5)
                if cancel_flags.get(uid): break
            if cancel_flags.get(uid): break
            item_counter[0] += 1

            if item["type"] in ("video_link", "youtube", "vimeo"):
                await update_prog(f"🎬 Downloading: `{trunc(item['name'],40)}`")
                prog_obj = _DLProgress()
                out_dir  = f"/tmp/mod_{uid}_{item_counter[0]}"
                try:
                    fname, title = await asyncio.get_event_loop().run_in_executor(
                        None, _do_ytdlp_to_file, item["url"], out_dir, prog_obj, quality)
                    fpath = Path(fname)
                    if fpath.exists():
                        await upload_file(ctx, uid, fpath,
                            f"{cap_base}\n🎬 _{trunc(title,50)}_",
                            status_msg=None)
                        fpath.unlink(missing_ok=True)
                        vid_done += 1
                    else:
                        vid_fail += 1
                except Exception as e:
                    log.error(f"Video DL failed: {e}")
                    vid_fail += 1
                finally:
                    _cleanup(out_dir)

            elif item["type"] in ("pdf", "mp4"):
                await update_prog(f"📥 Downloading: `{trunc(item['name'],40)}`")
                safe_n = re.sub(r"[^\w.\-]", "_", item["name"])[:60]
                fpath  = DL_DIR / safe_n

                async def _pdf_prog(pct, done, total, speed, eta):
                    pass  # silent

                path, err = await download_file_fast(
                    item["url"], fpath, progress_cb=_pdf_prog, uid=uid,
                    cancel_flags=cancel_flags, pause_flags=pause_flags)
                if path and path.exists():
                    await upload_file(ctx, uid, path,
                        f"{cap_base}\n📄 _{trunc(item['name'],50)}_",
                        status_msg=None)
                    path.unlink(missing_ok=True)
                    pdf_done += 1
                else:
                    pdf_fail += 1

    await safe_edit(prog,
        f"✅ *Module complete:* `{mod_title}`\n\n"
        f"🎬 Videos: {vid_done} ✅  {vid_fail} ❌\n"
        f"📄 PDFs: {pdf_done} ✅  {pdf_fail} ❌",
        parse_mode=ParseMode.MARKDOWN)

async def _extract_full_course(ctx, uid: int, course: dict, prog, quality: str = "best"):
    cidx = lls_state.get(uid, {}).get("ext_cidx", 0)
    modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}")
    if not modules:
        _, info, modules = await asyncio.get_event_loop().run_in_executor(
            None, fetch_course_detail, course["id"])
        lls_state.setdefault(uid, {})[f"ext_modules_{cidx}"] = modules

    for mi, mod in enumerate(modules):
        if cancel_flags.get(uid): break
        await _extract_module(ctx, uid, course, mod, mi, len(modules), prog, quality)

async def _download_all_pdfs(ctx, uid: int, course: dict, cidx: int, prog):
    modules = lls_state.get(uid, {}).get(f"ext_modules_{cidx}")
    if not modules:
        _, info, modules = await asyncio.get_event_loop().run_in_executor(
            None, fetch_course_detail, course["id"])
        lls_state.setdefault(uid, {})[f"ext_modules_{cidx}"] = modules

    pdf_count = done = fail = 0
    for mod in modules:
        for t in mod.get("topics", []):
            media = await extract_media_for_topic(t)
            pdf_count += sum(1 for m in media if m["type"] == "pdf")

    await safe_edit(prog,
        f"📄 *Found {pdf_count} PDFs*\n`{trunc(course['title'],50)}`\n\nDownloading…",
        parse_mode=ParseMode.MARKDOWN)

    for mod in modules:
        if cancel_flags.get(uid): break
        for t in mod.get("topics", []):
            if cancel_flags.get(uid): break
            media = await extract_media_for_topic(t)
            for item in media:
                if item["type"] != "pdf": continue
                if cancel_flags.get(uid): break
                safe_n = re.sub(r"[^\w.\-]", "_", item["name"])[:60]
                fpath  = DL_DIR / safe_n
                path, err = await download_file_fast(item["url"], fpath, uid=uid,
                    cancel_flags=cancel_flags, pause_flags=pause_flags)
                if path and path.exists():
                    await upload_file(ctx, uid, path,
                        f"📄 *{trunc(item['name'],60)}*\n🎓 _{trunc(course['title'],50)}_")
                    path.unlink(missing_ok=True)
                    done += 1
                else:
                    fail += 1

    await safe_edit(prog,
        f"✅ *PDFs complete*\n📄 {done} sent  ❌ {fail} failed",
        parse_mode=ParseMode.MARKDOWN)

# ═══════════════════════════════════════════════════════════════════════════════
# HTML LIBRARY GENERATOR (group scan via Pyrogram)
# ═══════════════════════════════════════════════════════════════════════════════
def _parse_group_input(text: str, msg=None):
    if msg and hasattr(msg, "forward_origin") and msg.forward_origin:
        fwd = msg.forward_origin
        if hasattr(fwd, "chat") and fwd.chat: return fwd.chat.id
    t = text.strip()
    try: return int(t)
    except ValueError: pass
    if t.startswith("@") or (t and not t.startswith("http")): return t.lstrip("@")
    return None

async def _do_generate(update: Update, ctx: ContextTypes.DEFAULT_TYPE, group_input):
    try:
        from html_gen import generate_combined_html
    except ImportError:
        await update.message.reply_text("❌ html_gen module not found."); return
    pc = await get_pyro()
    if not pc:
        await update.message.reply_text("❌ Pyrogram required for group scanning."); return
    status = await update.message.reply_text("🔗 Connecting to group…")
    try:
        chat = await pc.get_chat(group_input)
    except Exception as e:
        await safe_edit(status, f"❌ Cannot access group.\n`{str(e)[:200]}`",
                        parse_mode=ParseMode.MARKDOWN); return
    group_name = chat.title or str(chat.id)
    group_id   = chat.id
    folders    = {}
    count      = 0
    async for m in pc.get_chat_history(group_id):
        folder = "General"
        cap = m.caption or ""
        first = cap.strip().split("\n")[0].strip()
        if first: folder = first[:80]
        item = None
        if m.video:
            v = m.video
            item = {"id":f"msg_{m.id}","messageId":m.id,
                    "name":v.file_name or f"video_{m.id}.mp4",
                    "type":"video","size":v.file_size or 0,"duration":v.duration or 0}
        elif m.document:
            d2 = m.document; nm = d2.file_name or ""
            if d2.mime_type=="application/pdf" or nm.lower().endswith(".pdf"):
                item = {"id":f"msg_{m.id}","messageId":m.id,
                        "name":nm or f"doc_{m.id}.pdf","type":"pdf",
                        "size":d2.file_size or 0,"duration":0}
        if item:
            folders.setdefault(folder, []).append(item)
            count += 1
            if count % 25 == 0:
                await safe_edit(status,
                    f"📂 Scanning *{group_name}*…\nFound *{count}* items in *{len(folders)}* folders",
                    parse_mode=ParseMode.MARKDOWN)
    if not folders:
        await safe_edit(status, "❌ No videos/PDFs found."); return
    await safe_edit(status, "⚙️ Generating HTML…")
    folder_list = [{"name":k,"items":v} for k,v in sorted(folders.items())]
    courses_for_html = [{"id":str(group_id),"title":group_name,
                          "modules":[{"id":f["name"],"title":f["name"],
                                      "topics":[{"id":i["id"],"title":i["name"],
                                                 "video_url":"","pdf_url":""}
                                                for i in f["items"]]}
                                     for f in folder_list]}]
    html = generate_combined_html(courses_for_html)
    path = HTML_DIR / f"lib_{abs(group_id)}.html"
    path.write_text(html, encoding="utf-8")
    await upload_file(ctx, update.effective_chat.id, path,
        f"📚 *{group_name}*\n{count} files · Open in browser!", status_msg=status)
    path.unlink(missing_ok=True)

def _cleanup(directory, filename=""):
    try:
        if filename and os.path.exists(filename): os.remove(filename)
        if os.path.isdir(directory):
            for f in os.listdir(directory):
                try: os.remove(os.path.join(directory, f))
                except: pass
            try: os.rmdir(directory)
            except: pass
    except: pass

# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════
async def post_init(app):
    await get_pyro()
    await app.bot.set_my_commands([
        BotCommand("start",    "Home"),
        BotCommand("extract",  "Browse & extract Lawctopus courses"),
        BotCommand("change",   "Browse The Legal School courses"),
        BotCommand("combine",  "Build offline HTML (all courses)"),
        BotCommand("search",   "Search courses"),
        BotCommand("download", "Download video"),
        BotCommand("audio",    "Download audio"),
        BotCommand("info",     "Video info"),
        BotCommand("generate", "Scan Telegram group → HTML"),
        BotCommand("history",  "Download history"),
        BotCommand("stats",    "Stats"),
        BotCommand("status",   "Bot status"),
        BotCommand("stop",     "Stop current extraction"),
        BotCommand("pause",    "Pause"),
        BotCommand("resume",   "Resume"),
        BotCommand("help",     "Help"),
    ])

def main():
    load_history()
    log.info("🚀 Ultra Media + Course Bot starting…")
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .read_timeout(30)
        .write_timeout(30)
        .connect_timeout(30)
        .build()
    )
    app.add_handler(CommandHandler("start",    cmd_start))
    app.add_handler(CommandHandler("help",     cmd_help))
    app.add_handler(CommandHandler("status",   cmd_status))
    app.add_handler(CommandHandler("history",  cmd_history))
    app.add_handler(CommandHandler("stats",    cmd_stats))
    app.add_handler(CommandHandler("info",     cmd_info))
    app.add_handler(CommandHandler("download", cmd_download))
    app.add_handler(CommandHandler("audio",    cmd_audio))
    app.add_handler(CommandHandler("generate", cmd_generate))
    app.add_handler(CommandHandler("extract",  cmd_extract))
    app.add_handler(CommandHandler("change",   cmd_change))
    app.add_handler(CommandHandler("search",   cmd_search))
    app.add_handler(CommandHandler("combine",  cmd_combine))
    app.add_handler(CommandHandler("stop",     cmd_stop))
    app.add_handler(CommandHandler("pause",    cmd_pause))
    app.add_handler(CommandHandler("resume",   cmd_resume))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.FORWARDED & ~filters.COMMAND, handle_forward))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    log.info(f"✅ Auth ID: {get_auth_id()}")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)

if __name__ == "__main__":
    main()
