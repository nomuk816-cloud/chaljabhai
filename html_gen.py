"""
HTML course page generator — full-featured edition
• 5 themes (Dark / Light / Ocean / Forest / Sunset)
• Embedded Bunny CDN video players (click-to-load)
• Mark as Watched per topic (localStorage)
• Per-module + per-course watch-progress bars
• generate_combined_html() — ALL courses in one offline HTML file
"""
from __future__ import annotations
import html
import json
import re
from typing import Dict, List, Optional

# ── Themes ─────────────────────────────────────────────────────────────────────
THEMES = {
    "dark":   {"bg":"#0f1117","sidebar":"#1a1d2e","card":"#1e2235","accent":"#6c63ff","text":"#e0e0e0","muted":"#8b8fa8","border":"#2a2d45","header":"#151827","badge":"#2d3155","link":"#7c6fff","player":"#11141f"},
    "light":  {"bg":"#f0f2f8","sidebar":"#ffffff","card":"#ffffff","accent":"#4361ee","text":"#1a1a2e","muted":"#6b7280","border":"#e2e6f0","header":"#4361ee","badge":"#e8ecff","link":"#4361ee","player":"#e8ecff"},
    "ocean":  {"bg":"#0a1628","sidebar":"#0d1f3c","card":"#112240","accent":"#64ffda","text":"#ccd6f6","muted":"#8892b0","border":"#1d3a5e","header":"#0d1f3c","badge":"#1d3a5e","link":"#64ffda","player":"#0a1628"},
    "forest": {"bg":"#0d1f0d","sidebar":"#142414","card":"#1a2e1a","accent":"#4ade80","text":"#d1fae5","muted":"#86a897","border":"#2d4a2d","header":"#142414","badge":"#2d4a2d","link":"#4ade80","player":"#0d1f0d"},
    "sunset": {"bg":"#1a0a1e","sidebar":"#2d0f35","card":"#3a1245","accent":"#f97316","text":"#fde8ff","muted":"#c084fc","border":"#4a1a5a","header":"#2d0f35","badge":"#4a1a5a","link":"#f97316","player":"#1a0a1e"},
}

def _e(t) -> str:
    return html.escape(str(t or ""))

def _j(v) -> str:
    return json.dumps(v, ensure_ascii=False)

# ── Media extractor ────────────────────────────────────────────────────────────
def _extract_media(content: str, title: str = "") -> list:
    media, seen = [], set()
    for m in re.finditer(r'iframe[^>]+src=["\']([^"\']*(?:mediadelivery|bunny)[^"\']*)["\']', content):
        u = m.group(1)
        if u not in seen:
            seen.add(u)
            media.append({"type": "video_link", "url": u, "embed": u, "name": title or "Video"})
    for m in re.finditer(r'iframe[^>]+src=["\']([^"\']*(?:youtube\.com/embed|youtu\.be)[^"\']*)["\']', content):
        u = m.group(1)
        if u not in seen:
            seen.add(u)
            media.append({"type": "youtube", "url": u, "embed": u, "name": title or "YouTube"})
    for m in re.finditer(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', content, re.I):
        u = m.group(1)
        if not u.startswith("http"):
            u = "https://www.lawctopuslawschool.com" + u
        if u not in seen:
            seen.add(u)
            fname = u.split("/")[-1].split("?")[0] or "document.pdf"
            media.append({"type": "pdf", "url": u, "embed": None, "name": fname})
    for m in re.finditer(r'(https://[^"\'<>\s]+/wp-content/uploads/[^"\'<>\s]+\.pdf)', content, re.I):
        u = m.group(1)
        if u not in seen:
            seen.add(u)
            media.append({"type": "pdf", "url": u, "embed": None,
                          "name": u.split("/")[-1].split("?")[0] or "document.pdf"})
    for m in re.finditer(
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]*download[^>]*>|<a[^>]*download[^>]*href=["\']([^"\']+)["\']',
            content, re.I):
        u = (m.group(1) or m.group(2) or "").strip()
        if not u or not u.startswith("http"): continue
        ext = u.split("?")[0].rsplit(".", 1)[-1].lower()
        if ext == "pdf" and u not in seen:
            seen.add(u)
            media.append({"type": "pdf", "url": u, "embed": None,
                          "name": u.split("/")[-1].split("?")[0] or "document.pdf"})
    return media

# ── Shared CSS + JS strings ────────────────────────────────────────────────────
def _theme_css() -> str:
    out = ""
    for tid, t in THEMES.items():
        out += f"""[data-theme="{tid}"]{{
  --bg:{t['bg']};--sidebar:{t['sidebar']};--card:{t['card']};
  --accent:{t['accent']};--text:{t['text']};--muted:{t['muted']};
  --border:{t['border']};--header:{t['header']};--badge:{t['badge']};
  --link:{t['link']};--player:{t['player']};
}}\n"""
    return out

SHARED_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--text);min-height:100vh;transition:background .3s,color .3s}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
::-webkit-scrollbar{width:5px;height:5px}
::-webkit-scrollbar-track{background:var(--bg)}
::-webkit-scrollbar-thumb{background:var(--border);border-radius:3px}
::-webkit-scrollbar-thumb:hover{background:var(--accent)}
.hidden{display:none!important}

.layout{display:flex;min-height:100vh}
.sidebar{width:230px;min-width:230px;background:var(--sidebar);border-right:1px solid var(--border);padding:16px;display:flex;flex-direction:column;gap:6px;position:sticky;top:0;height:100vh;overflow-y:auto}
.main{flex:1;padding:28px;max-width:980px}

.sidebar-logo{font-size:18px;font-weight:700;color:var(--accent);padding:0 8px 12px;border-bottom:1px solid var(--border);margin-bottom:6px}
.s-section{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);padding:8px 8px 3px}
.s-btn{width:100%;text-align:left;padding:7px 12px;border-radius:8px;border:none;background:transparent;color:var(--text);cursor:pointer;font-size:13px;transition:.15s}
.s-btn:hover,.s-btn.active{background:var(--badge);color:var(--accent)}
.s-divider{height:1px;background:var(--border);margin:6px 0}
.s-nav a{display:block;padding:7px 12px;border-radius:8px;color:var(--muted);font-size:13px;transition:.15s}
.s-nav a:hover{color:var(--accent);background:var(--badge);text-decoration:none}

.course-hdr{background:var(--header);border:1px solid var(--border);border-radius:14px;padding:24px 28px;margin-bottom:24px}
.course-title{font-size:24px;font-weight:700;line-height:1.3;margin-bottom:10px}
.course-meta{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:14px}
.chip{background:var(--badge);border:1px solid var(--border);padding:3px 11px;border-radius:20px;font-size:12px;color:var(--muted)}
.chip span{color:var(--accent);font-weight:600}
.course-desc{color:var(--muted);font-size:13px;line-height:1.6}
.course-link{display:inline-block;margin-top:12px;padding:7px 18px;background:var(--accent);color:#fff;border-radius:8px;font-size:13px;font-weight:600;transition:.2s}
.course-link:hover{opacity:.85;text-decoration:none}

.overall-progress{margin-bottom:20px}
.prog-label{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-bottom:5px}
.prog-bar-wrap{background:var(--badge);border-radius:20px;height:8px;overflow:hidden}
.prog-bar-fill{background:var(--accent);height:100%;border-radius:20px;transition:width .5s}

.stats-bar{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}
.stat-card{flex:1;min-width:90px;background:var(--card);border:1px solid var(--border);border-radius:10px;padding:14px;text-align:center}
.stat-num{font-size:22px;font-weight:700;color:var(--accent)}
.stat-label{font-size:11px;color:var(--muted);margin-top:3px}

.search-wrap{margin-bottom:16px;position:relative}
.search-wrap input{width:100%;padding:9px 14px 9px 38px;background:var(--card);border:1px solid var(--border);border-radius:10px;color:var(--text);font-size:13px;outline:none;transition:.2s}
.search-wrap input:focus{border-color:var(--accent)}
.search-wrap input::placeholder{color:var(--muted)}
.search-wrap::before{content:'🔍';position:absolute;left:11px;top:50%;transform:translateY(-50%);font-size:13px}

.controls{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:14px}
.ctrl-btn{padding:5px 13px;border-radius:8px;border:1px solid var(--border);background:var(--card);color:var(--text);cursor:pointer;font-size:12px;transition:.2s}
.ctrl-btn:hover{border-color:var(--accent);color:var(--accent)}

.modules{display:flex;flex-direction:column;gap:9px}
.module{background:var(--card);border:1px solid var(--border);border-radius:12px;overflow:hidden;transition:border-color .2s}
.module:hover{border-color:var(--accent)}
.mod-hdr{padding:14px 18px;cursor:pointer;display:flex;align-items:center;justify-content:space-between;user-select:none}
.mod-hdr:hover{background:var(--badge)}
.mod-left{display:flex;align-items:center;gap:10px}
.mod-arrow{color:var(--accent);font-size:11px;transition:.25s;display:inline-block}
.mod-arrow.open{transform:rotate(90deg)}
.mod-num{font-size:11px;background:var(--accent);color:#fff;padding:2px 8px;border-radius:20px;font-weight:600}
.mod-title{font-size:14px;font-weight:600}
.mod-right{display:flex;align-items:center;gap:8px}
.mod-badge{background:var(--badge);color:var(--muted);padding:2px 9px;border-radius:20px;font-size:11px}
.mod-prog{font-size:11px;color:var(--accent)}
.mod-body{padding:0 10px 10px;display:flex;flex-direction:column;gap:5px}

.topic{border-radius:8px;padding:10px 13px;border:1px solid var(--border);background:var(--sidebar);transition:.2s}
.topic:hover{border-color:var(--accent);background:var(--badge)}
.topic-hdr{display:flex;align-items:flex-start;gap:8px;margin-bottom:7px}
.topic-icon{font-size:15px;flex-shrink:0;margin-top:1px}
.topic-info{flex:1}
.topic-title{font-size:13px;font-weight:500;line-height:1.4}

.watch-btn{margin-top:6px;padding:3px 11px;border-radius:20px;border:1px solid var(--border);background:transparent;color:var(--muted);cursor:pointer;font-size:11px;transition:.2s;display:inline-flex;align-items:center;gap:5px}
.watch-btn:hover{border-color:var(--accent);color:var(--accent)}
.watch-btn.watched{background:var(--accent);color:#fff;border-color:var(--accent)}
.watch-btn.watched::before{content:'✓ ';}

.video-box{margin-top:8px;border-radius:8px;overflow:hidden;background:var(--player);border:1px solid var(--border)}
.vid-placeholder{display:flex;align-items:center;justify-content:center;gap:12px;padding:18px;cursor:pointer;transition:.2s}
.vid-placeholder:hover{background:var(--badge)}
.vid-play-btn{width:44px;height:44px;border-radius:50%;background:var(--accent);display:flex;align-items:center;justify-content:center;color:#fff;font-size:18px;flex-shrink:0;transition:.2s}
.vid-placeholder:hover .vid-play-btn{transform:scale(1.1)}
.vid-placeholder-text{font-size:13px;color:var(--muted)}
.vid-placeholder-title{font-size:13px;font-weight:500;color:var(--text);margin-bottom:2px}
.video-frame{width:100%;aspect-ratio:16/9;border:none;display:block}

.pdf-link{display:inline-flex;align-items:center;gap:7px;padding:5px 12px;border-radius:7px;font-size:12px;font-weight:500;background:rgba(239,68,68,.1);color:#f87171;border:1px solid rgba(239,68,68,.25);transition:.2s;margin-top:6px}
.pdf-link:hover{background:rgba(239,68,68,.2);text-decoration:none;transform:translateY(-1px)}
.pdf-embed-box{margin-top:8px;border-radius:8px;overflow:hidden;border:1px solid var(--border);background:var(--player)}
.pdf-embed-box iframe{width:100%;height:600px;border:none;display:block}

.copy-link-btn{display:inline-flex;align-items:center;gap:5px;padding:4px 11px;border-radius:7px;font-size:11px;font-weight:500;background:rgba(108,99,255,.12);color:var(--accent);border:1px solid rgba(108,99,255,.3);cursor:pointer;transition:.2s;margin-top:5px;margin-left:6px}
.copy-link-btn:hover{background:rgba(108,99,255,.25)}
.media-actions{display:flex;align-items:center;flex-wrap:wrap;gap:4px;margin-top:6px}
#toast{position:fixed;bottom:24px;right:24px;background:var(--accent);color:#fff;padding:10px 18px;border-radius:8px;font-size:13px;font-weight:500;z-index:9999;opacity:0;transition:opacity .3s;pointer-events:none}

.page-footer{margin-top:36px;padding-top:18px;border-top:1px solid var(--border);color:var(--muted);font-size:11px;text-align:center}

.pin-mod-btn{padding:2px 9px;border-radius:6px;border:1px solid var(--border);background:transparent;color:var(--muted);cursor:pointer;font-size:10px;transition:.2s;line-height:1.6}
.pin-mod-btn:hover{color:var(--accent);border-color:var(--accent);background:var(--badge)}
.pin-mod-btn.pinned{color:var(--accent);border-color:var(--accent);background:var(--badge)}
.module.mod-pinned{border-left:3px solid var(--accent) !important}

.c-pin-btn{padding:1px 7px;border-radius:5px;border:1px solid var(--border);background:transparent;color:var(--muted);cursor:pointer;font-size:10px;transition:.2s;float:right;margin-top:1px}
.c-pin-btn:hover,.c-pin-btn.pinned{color:var(--accent);border-color:var(--accent);background:var(--badge)}
.c-item.pinned-course{border-left:2px solid var(--accent)}

@media(max-width:768px){
  .layout{flex-direction:column}
  .sidebar{width:100%;height:auto;position:static;flex-direction:row;flex-wrap:wrap;padding:10px}
  .sidebar-logo{width:100%}
  .s-section{display:none}
  .main{padding:14px}
  .course-title{font-size:18px}
  .pdf-embed-box iframe{height:400px}
}
"""

SHARED_JS = r"""
function setTheme(t){
  document.documentElement.setAttribute('data-theme',t);
  localStorage.setItem('lls_theme',t);
  document.querySelectorAll('.s-btn[data-theme]').forEach(b=>b.classList.toggle('active',b.dataset.theme===t));
}
(function(){setTheme(localStorage.getItem('lls_theme')||'dark');})();

function toggleMod(i){
  const b=document.getElementById('mb'+i), a=document.getElementById('ma'+i);
  const open=b.style.display!=='none';
  b.style.display=open?'none':'flex';
  if(!open){b.style.flexDirection='column';b.style.gap='5px';}
  a.classList.toggle('open',!open);
}
function expandAll(){
  document.querySelectorAll('.mod-body').forEach((b,i)=>{
    b.style.display='flex';b.style.flexDirection='column';b.style.gap='5px';
    const a=document.getElementById('ma'+i);if(a)a.classList.add('open');
  });
}
function collapseAll(){
  document.querySelectorAll('.mod-body').forEach((b,i)=>{
    b.style.display='none';
    const a=document.getElementById('ma'+i);if(a)a.classList.remove('open');
  });
}

function loadVideo(el){
  const box=el.closest('.video-box');
  let src=box.dataset.src;
  el.style.display='none';
  const fr=box.querySelector('.video-frame');
  if(!src.includes('autoplay=')){
    src+=( src.includes('?')?'&':'?' )+'autoplay=true';
  }
  fr.src=src;
  fr.style.display='block';
}

function loadPdf(btn){
  const box=btn.closest('.pdf-embed-box');
  const url=box.dataset.src;
  btn.style.display='none';
  const fr=box.querySelector('iframe');
  fr.src=url;
  fr.style.display='block';
  fr.onerror=function(){showPdfFallback(box,url);};
  setTimeout(function(){
    try{
      if(!fr.contentDocument||fr.contentDocument.body===null||fr.contentDocument.body.childElementCount===0){
        showPdfFallback(box,url);
      }
    }catch(e){}
  },4000);
}
function showPdfFallback(box,url){
  const fr=box.querySelector('iframe');
  if(fr&&fr.style.display!=='none'){
    fr.style.display='none';
    const msg=document.createElement('div');
    msg.style.cssText='padding:18px;text-align:center;color:var(--muted);font-size:13px';
    msg.innerHTML='⚠️ Cannot preview this PDF inline.<br><a style="color:var(--accent)" href="'+url+'" target="_blank">⬇ Open PDF in new tab</a>';
    box.appendChild(msg);
  }
}

function copyLink(url){
  if(navigator.clipboard&&navigator.clipboard.writeText){
    navigator.clipboard.writeText(url).then(()=>showToast('✅ Link copied!')).catch(()=>_copyFallback(url));
  } else { _copyFallback(url); }
}
function _copyFallback(url){
  const ta=document.createElement('textarea');
  ta.value=url; ta.style.position='fixed'; ta.style.opacity='0';
  document.body.appendChild(ta); ta.select();
  try{ document.execCommand('copy'); showToast('✅ Link copied!'); }
  catch(e){ showToast('❌ Copy failed'); }
  document.body.removeChild(ta);
}
function showToast(msg){
  let t=document.getElementById('toast');
  if(!t){ t=document.createElement('div'); t.id='toast'; document.body.appendChild(t); }
  t.textContent=msg; t.style.opacity='1';
  clearTimeout(t._to); t._to=setTimeout(()=>{ t.style.opacity='0'; },2200);
}

function _wKey(cid){return 'lls_w_'+cid;}
function getWatched(cid){return new Set(JSON.parse(localStorage.getItem(_wKey(cid))||'[]'));}
function saveWatched(cid,s){localStorage.setItem(_wKey(cid),JSON.stringify([...s]));}
function toggleWatched(btn,cid,tid){
  const s=getWatched(cid);
  if(s.has(tid)){s.delete(tid);btn.classList.remove('watched');btn.textContent='Mark as watched';}
  else{s.add(tid);btn.classList.add('watched');btn.textContent='Watched';}
  saveWatched(cid,s);
  refreshProgress(cid);
}
function initWatched(cid){
  const s=getWatched(cid);
  document.querySelectorAll('[data-tid]').forEach(btn=>{
    if(s.has(btn.dataset.tid)){btn.classList.add('watched');btn.textContent='Watched';}
  });
  refreshProgress(cid);
}
function refreshProgress(cid){
  const s=getWatched(cid);
  const total=document.querySelectorAll('[data-tid]').length;
  const done=s.size;
  const pct=total?Math.round(done/total*100):0;
  const fill=document.getElementById('progFill');
  const lbl=document.getElementById('progLbl');
  if(fill)fill.style.width=pct+'%';
  if(lbl)lbl.textContent=`${done} / ${total} watched (${pct}%)`;
  document.querySelectorAll('.mod-prog').forEach(el=>{
    const modI=el.dataset.mod;
    const modBtns=[...document.querySelectorAll(`[data-tid][data-mod="${modI}"]`)];
    const modDone=modBtns.filter(b=>s.has(b.dataset.tid)).length;
    el.textContent=modDone===modBtns.length && modBtns.length>0?'✓ Done':`${modDone}/${modBtns.length}`;
  });
}

function filterSearch(q){
  q=q.toLowerCase();
  document.querySelectorAll('.topic').forEach(t=>{
    t.classList.toggle('hidden',q.length>0&&!t.dataset.title.includes(q));
  });
  if(q.length>0){
    document.querySelectorAll('.module').forEach((m,i)=>{
      const vis=[...m.querySelectorAll('.topic:not(.hidden)')].length>0;
      const b=document.getElementById('mb'+i);
      if(b){b.style.display=vis?'flex':'none';b.style.flexDirection='column';b.style.gap='5px';}
      const a=document.getElementById('ma'+i);if(a)a.classList.toggle('open',vis);
    });
  }
}
function filterKind(k){
  document.querySelectorAll('.topic').forEach(t=>{
    t.classList.toggle('hidden',k!=='all'&&t.dataset.kind!==k);
  });
  if(k!=='all')expandAll();
}
document.addEventListener('DOMContentLoaded',()=>{
  const b=document.getElementById('mb0');
  if(b){b.style.display='flex';b.style.flexDirection='column';b.style.gap='5px';}
  const a=document.getElementById('ma0');if(a)a.classList.add('open');
});

function _mpKey(cid){return 'lls_mpin_'+cid;}
function getPinnedMods(cid){return new Set(JSON.parse(localStorage.getItem(_mpKey(cid))||'[]'));}
function savePinnedMods(cid,s){localStorage.setItem(_mpKey(cid),JSON.stringify([...s]));}
function toggleModPin(btn,cid,mi){
  event.stopPropagation();
  const s=getPinnedMods(cid);
  const key=String(mi);
  if(s.has(key)){s.delete(key);btn.classList.remove('pinned');btn.textContent='📌 Pin';}
  else{s.add(key);btn.classList.add('pinned');btn.textContent='📌 Pinned';}
  savePinnedMods(cid,s);
  reorderPinnedMods(cid);
}
function reorderPinnedMods(cid){
  const s=getPinnedMods(cid);
  const container=document.querySelector('.modules');
  if(!container) return;
  const mods=[...container.querySelectorAll('.module')];
  mods.forEach(m=>{
    const idx=m.getAttribute('data-mi');
    if(s.has(idx)){m.classList.add('mod-pinned');}else{m.classList.remove('mod-pinned');}
  });
  const pinned=mods.filter(m=>m.classList.contains('mod-pinned'));
  const rest=mods.filter(m=>!m.classList.contains('mod-pinned'));
  [...pinned,...rest].forEach(m=>container.appendChild(m));
}
function initModPins(cid){
  const s=getPinnedMods(cid);
  document.querySelectorAll('[data-pinmod]').forEach(btn=>{
    if(s.has(btn.dataset.pinmod)){btn.classList.add('pinned');btn.textContent='📌 Pinned';}
  });
  reorderPinnedMods(cid);
}

function _cpKey(){return 'lls_cpinned';}
function getPinnedCourses(){return new Set(JSON.parse(localStorage.getItem(_cpKey())||'[]'));}
function savePinnedCourses(s){localStorage.setItem(_cpKey(),JSON.stringify([...s]));}
function toggleCoursePin(e,cid){
  e.stopPropagation();
  const s=getPinnedCourses();
  if(s.has(cid)){s.delete(cid);}else{s.add(cid);}
  savePinnedCourses(s);
  renderList(document.getElementById('cSearch')?document.getElementById('cSearch').value:'');
}
"""

# ── Single-course HTML ─────────────────────────────────────────────────────────
def generate_course_html(course: Dict, modules: List[Dict], info: Dict) -> str:
    cid    = _e(course.get("id", "0"))
    title  = _e(course.get("title", info.get("title", "Course")))
    dur    = _e(info.get("duration", course.get("duration", "")))
    fee    = _e(info.get("fee", course.get("fee", "")))
    live   = _e(str(info.get("live", "")))
    rec    = _e(str(info.get("recorded", "")))
    desc   = _e((info.get("description") or "").strip())
    link   = _e(info.get("link", course.get("link", "")))
    n_mods = len(modules)
    n_tops = sum(len(m.get("topics", [])) for m in modules)

    mods_html = ""
    for mi, mod in enumerate(modules):
        mod_title = _e(mod.get("title", f"Module {mi+1}"))
        topics    = mod.get("topics", [])
        tops_html = ""
        for t in topics:
            tid      = _e(t.get("id", f"t{mi}"))
            t_title  = _e(t.get("title", "Topic"))
            content  = t.get("content", "")
            permalink= _e(t.get("permalink", ""))
            media    = _extract_media(content, t.get("title",""))

            if "mediadelivery" in content or "bunny" in content:
                icon, kind = "🎬", "video"
            elif ".pdf" in content.lower():
                icon, kind = "📄", "pdf"
            else:
                icon, kind = "📝", "lesson"

            media_html = ""
            for m in media:
                if m["type"] in ("video_link", "youtube", "vimeo"):
                    embed_url = _e(m["embed"] or m["url"])
                    raw_url   = (m["embed"] or m["url"]).replace("'", "%27")
                    allow = "accelerometer;gyroscope;autoplay;encrypted-media;picture-in-picture;fullscreen"
                    media_html += f"""
<div class="video-box" data-src="{embed_url}">
  <div class="vid-placeholder" onclick="loadVideo(this)">
    <div class="vid-play-btn">▶</div>
    <div>
      <div class="vid-placeholder-title">{_e(m['name'][:60])}</div>
      <div class="vid-placeholder-text">Click to play video</div>
    </div>
  </div>
  <iframe class="video-frame" style="display:none"
    allow="{allow}" allowfullscreen referrerpolicy="origin"></iframe>
</div>
<div class="media-actions">
  <button class="copy-link-btn" onclick="copyLink('{raw_url}')">📋 Copy Video Link</button>
</div>"""
                elif m["type"] == "pdf":
                    raw_url = m["url"].replace("'", "%27")
                    media_html += f"""
<div class="pdf-embed-box" data-src="{_e(m['url'])}">
  <div class="vid-placeholder" onclick="loadPdf(this)" style="padding:14px">
    <div class="vid-play-btn" style="background:#e53e3e">📄</div>
    <div>
      <div class="vid-placeholder-title">{_e(m['name'][:60])}</div>
      <div class="vid-placeholder-text">Click to open PDF inline</div>
    </div>
  </div>
  <iframe style="display:none" allowfullscreen></iframe>
</div>
<div class="media-actions">
  <a class="pdf-link" href="{_e(m['url'])}" target="_blank">⬇ Download PDF</a>
  <button class="copy-link-btn" onclick="copyLink('{raw_url}')">📋 Copy PDF Link</button>
</div>"""

            if not media_html and permalink:
                media_html = f'<a class="pdf-link" href="{permalink}" target="_blank">🔗 Open lesson</a>'

            tops_html += f"""
<div class="topic" data-kind="{kind}" data-title="{t_title.lower()}">
  <div class="topic-hdr">
    <span class="topic-icon">{icon}</span>
    <div class="topic-info">
      <div class="topic-title">{t_title}</div>
      <button class="watch-btn" data-tid="{tid}" data-mod="{mi}"
        onclick="toggleWatched(this,'{cid}','{tid}')">Mark as watched</button>
    </div>
  </div>
  {media_html}
</div>"""

        mods_html += f"""
<div class="module" id="mod{mi}" data-mi="{mi}">
  <div class="mod-hdr" onclick="toggleMod({mi})">
    <div class="mod-left">
      <span class="mod-arrow" id="ma{mi}">▶</span>
      <span class="mod-num">M{mi+1}</span>
      <span class="mod-title">{mod_title}</span>
    </div>
    <div class="mod-right">
      <button class="pin-mod-btn" data-pinmod="{mi}"
        onclick="toggleModPin(this,'{cid}','{mi}')">📌 Pin</button>
      <span class="mod-badge">{len(topics)} topics</span>
      <span class="mod-prog" data-mod="{mi}">0/{len(topics)}</span>
    </div>
  </div>
  <div class="mod-body" id="mb{mi}" style="display:none">{tops_html}</div>
</div>"""

    theme_btns = "\n".join(
        f'<button class="s-btn" data-theme="{tid}" onclick="setTheme(\'{tid}\')">{lbl}</button>'
        for tid, lbl in [("dark","🌙 Dark"),("light","☀️ Light"),("ocean","🌊 Ocean"),("forest","🌿 Forest"),("sunset","🌅 Sunset")]
    )

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
{_theme_css()}
{SHARED_CSS}
</style>
</head><body>
<div class="layout">
<aside class="sidebar">
  <div class="sidebar-logo">📚 LLS</div>
  <div class="s-section">Themes</div>
  {theme_btns}
  <div class="s-divider"></div>
  <div class="s-section">Navigate</div>
  <nav class="s-nav">
    <a href="#course-info">📖 Course Info</a>
    <a href="#modules" onclick="expandAll()">⬇ Expand All</a>
    <a href="#modules" onclick="collapseAll()">⬆ Collapse All</a>
  </nav>
  <div class="s-divider"></div>
  <div class="s-section">Filter</div>
  <nav class="s-nav">
    <a href="#" onclick="filterKind('all')">🔘 All</a>
    <a href="#" onclick="filterKind('video')">🎬 Videos</a>
    <a href="#" onclick="filterKind('pdf')">📄 PDFs</a>
  </nav>
</aside>
<main class="main">
  <section class="course-hdr" id="course-info">
    <div class="course-title">{title}</div>
    <div class="course-meta">
      {f'<div class="chip">🗓 <span>{dur}</span></div>' if dur else ''}
      {f'<div class="chip">💰 <span>₹{fee}</span></div>' if fee else ''}
      {f'<div class="chip">🎥 Live <span>{live}</span></div>' if live else ''}
      {f'<div class="chip">⏱ Recorded <span>{rec}h</span></div>' if rec else ''}
    </div>
    {f'<p class="course-desc">{desc}</p>' if desc else ''}
    {f'<a class="course-link" href="{link}" target="_blank">🔗 Open Course Page</a>' if link else ''}
  </section>

  <div class="overall-progress">
    <div class="prog-label">
      <span>Watch Progress</span>
      <span id="progLbl">0 / {n_tops} watched (0%)</span>
    </div>
    <div class="prog-bar-wrap"><div class="prog-bar-fill" id="progFill" style="width:0%"></div></div>
  </div>

  <div class="stats-bar">
    <div class="stat-card"><div class="stat-num">{n_mods}</div><div class="stat-label">Modules</div></div>
    <div class="stat-card"><div class="stat-num">{n_tops}</div><div class="stat-label">Topics</div></div>
    <div class="stat-card"><div class="stat-num">{live or '—'}</div><div class="stat-label">Live</div></div>
    <div class="stat-card"><div class="stat-num">{rec or '—'}</div><div class="stat-label">Rec hrs</div></div>
  </div>

  <section id="modules">
    <div class="search-wrap">
      <input type="text" placeholder="Search topics…" oninput="filterSearch(this.value)">
    </div>
    <div class="controls">
      <button class="ctrl-btn" onclick="expandAll()">⬇ Expand All</button>
      <button class="ctrl-btn" onclick="collapseAll()">⬆ Collapse All</button>
      <button class="ctrl-btn" onclick="filterKind('video')">🎬 Videos</button>
      <button class="ctrl-btn" onclick="filterKind('pdf')">📄 PDFs</button>
      <button class="ctrl-btn" onclick="filterKind('all')">🔘 All</button>
    </div>
    <div class="modules">{mods_html}</div>
  </section>

  <div class="page-footer">Lawctopus Law School · {n_mods} modules · {n_tops} topics</div>
</main></div>
<div id="toast"></div>
<script>
{SHARED_JS}
document.addEventListener('DOMContentLoaded',()=>{{
  initWatched('{cid}');
  initModPins('{cid}');
}});
</script>
</body></html>"""


# ── Combined HTML (all courses) ────────────────────────────────────────────────
def generate_combined_html(courses_data: List[Dict]) -> str:
    js_courses = []
    for c in courses_data:
        mods = []
        for mod in c.get("modules", []):
            tops = []
            for t in mod.get("topics", []):
                tops.append({
                    "id":    t.get("id",""),
                    "title": t.get("title",""),
                    "video_url": t.get("video_url",""),
                    "pdf_url":   t.get("pdf_url",""),
                    "kind": "video" if t.get("video_url") else ("pdf" if t.get("pdf_url") else "lesson"),
                })
            mods.append({"id": mod.get("id",""), "title": mod.get("title",""), "topics": tops})
        js_courses.append({
            "id":       c.get("id",""),
            "title":    c.get("title",""),
            "duration": c.get("duration",""),
            "fee":      c.get("fee",""),
            "link":     c.get("link",""),
            "modules":  mods,
            "n_topics": sum(len(m.get("topics",[])) for m in mods),
        })

    theme_btns = "\n".join(
        f'<button class="s-btn" data-theme="{tid}" onclick="setTheme(\'{tid}\')">{lbl}</button>'
        for tid, lbl in [("dark","🌙 Dark"),("light","☀️ Light"),("ocean","🌊 Ocean"),("forest","🌿 Forest"),("sunset","🌅 Sunset")]
    )
    n_courses = len(js_courses)

    combined_css = """
.app{display:flex;min-height:100vh}
.c-sidebar{width:260px;min-width:260px;background:var(--sidebar);border-right:1px solid var(--border);display:flex;flex-direction:column;position:sticky;top:0;height:100vh;overflow:hidden}
.c-panel{flex:1;overflow-y:auto;padding:24px;max-width:960px}
.c-search-wrap{padding:10px 12px;border-bottom:1px solid var(--border);position:relative}
.c-search-wrap input{width:100%;padding:7px 12px 7px 32px;background:var(--card);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:12px;outline:none}
.c-search-wrap input:focus{border-color:var(--accent)}
.c-search-wrap::before{content:'🔍';position:absolute;left:22px;top:50%;transform:translateY(-50%);font-size:12px}
.c-list{flex:1;overflow-y:auto;padding:8px}
.c-item{padding:9px 12px;border-radius:9px;cursor:pointer;border:1px solid transparent;margin-bottom:3px;transition:.15s}
.c-item:hover{background:var(--badge);border-color:var(--border)}
.c-item.active{background:var(--badge);border-color:var(--accent)}
.c-item-title{font-size:12px;font-weight:500;color:var(--text);line-height:1.4;margin-bottom:4px}
.c-item-meta{font-size:10px;color:var(--muted)}
.c-item-prog{height:3px;background:var(--border);border-radius:2px;margin-top:5px;overflow:hidden}
.c-item-prog-fill{height:100%;background:var(--accent);border-radius:2px;transition:width .4s}
.c-logo{padding:12px 14px;border-bottom:1px solid var(--border);font-size:16px;font-weight:700;color:var(--accent);display:flex;align-items:center;gap:8px}
.c-theme-row{padding:8px;border-bottom:1px solid var(--border);display:flex;flex-wrap:wrap;gap:4px}
.c-theme-row .s-btn{flex:1;min-width:60px;padding:4px 6px;font-size:11px;border-radius:6px}
.welcome{display:flex;flex-direction:column;align-items:center;justify-content:center;height:70vh;color:var(--muted);text-align:center;gap:14px}
.welcome h2{font-size:22px;color:var(--text)}
.welcome p{font-size:14px;max-width:400px}
.cv-hdr{background:var(--header);border:1px solid var(--border);border-radius:12px;padding:20px 24px;margin-bottom:20px}
.cv-title{font-size:20px;font-weight:700;margin-bottom:8px}
.cv-progress{margin-bottom:16px}
"""

    combined_js = r"""
const COURSES = __COURSES_JSON__;
let activeCourse = -1;

function renderList(filter=''){
  const list = document.getElementById('courseList');
  const pinned = getPinnedCourses();
  list.innerHTML='';
  const ordered = [];
  COURSES.forEach((c,i)=>{ if(pinned.has(c.id)) ordered.push({c,i}); });
  COURSES.forEach((c,i)=>{ if(!pinned.has(c.id)) ordered.push({c,i}); });
  ordered.forEach(({c,i})=>{
    if(filter && !c.title.toLowerCase().includes(filter.toLowerCase())) return;
    const watched = getWatched(c.id).size;
    const total   = c.n_topics;
    const pct     = total ? Math.round(watched/total*100) : 0;
    const isPinned = pinned.has(c.id);
    const el = document.createElement('div');
    el.className = 'c-item' + (i===activeCourse?' active':'') + (isPinned?' pinned-course':'');
    el.dataset.idx = i;
    el.innerHTML = `
      <button class="c-pin-btn${isPinned?' pinned':''}" onclick="toggleCoursePin(event,'${c.id}')">${isPinned?'📌':'📌'}</button>
      <div class="c-item-title">${esc(c.title)}</div>
      <div class="c-item-meta">${c.modules.length} modules · ${total} topics · ${pct}% watched</div>
      <div class="c-item-prog"><div class="c-item-prog-fill" style="width:${pct}%"></div></div>`;
    el.onclick = () => openCourse(i);
    list.appendChild(el);
  });
}

function esc(s){ const d=document.createElement('div'); d.textContent=s||''; return d.innerHTML; }

function openCourse(idx){
  activeCourse = idx;
  renderList(document.getElementById('cSearch').value);
  const c = COURSES[idx];
  const panel = document.getElementById('panel');
  const wSet = getWatched(c.id);
  const total = c.n_topics;
  const done  = wSet.size;
  const pct   = total ? Math.round(done/total*100) : 0;
  let modsHtml = '';
  c.modules.forEach((mod, mi) => {
    const modDone = mod.topics.filter(t=>wSet.has(t.id)).length;
    let topsHtml = '';
    mod.topics.forEach(t => {
      const icon = t.kind==='video'?'🎬':t.kind==='pdf'?'📄':'📝';
      const isW  = wSet.has(t.id);
      let mediaHtml = '';
      if(t.video_url){
        const vSafe = t.video_url.replace(/'/g,"%27");
        mediaHtml = `
<div class="video-box" data-src="${esc(t.video_url)}">
  <div class="vid-placeholder" onclick="loadVideo(this)">
    <div class="vid-play-btn">▶</div>
    <div>
      <div class="vid-placeholder-title">${esc(t.title)}</div>
      <div class="vid-placeholder-text">Click to play video</div>
    </div>
  </div>
  <iframe class="video-frame" style="display:none"
    allow="accelerometer;gyroscope;autoplay;encrypted-media;picture-in-picture;fullscreen"
    allowfullscreen referrerpolicy="origin"></iframe>
</div>
<div class="media-actions">
  <button class="copy-link-btn" onclick="copyLink('${vSafe}')">📋 Copy Video Link</button>
</div>`;
      }
      if(t.pdf_url){
        const pdfSafe = t.pdf_url.replace(/'/g,'%27');
        mediaHtml += `
<div class="pdf-embed-box" data-src="${esc(t.pdf_url)}">
  <div class="vid-placeholder" onclick="loadPdf(this)" style="padding:14px">
    <div class="vid-play-btn" style="background:#e53e3e">📄</div>
    <div>
      <div class="vid-placeholder-title">${esc(t.title)}</div>
      <div class="vid-placeholder-text">Click to open PDF inline</div>
    </div>
  </div>
  <iframe style="display:none" allowfullscreen></iframe>
</div>
<div class="media-actions">
  <a class="pdf-link" href="${esc(t.pdf_url)}" target="_blank">⬇ Download PDF</a>
  <button class="copy-link-btn" onclick="copyLink('${pdfSafe}')">📋 Copy PDF Link</button>
</div>`;
      }
      const wBtnCls = isW ? 'watch-btn watched' : 'watch-btn';
      const wBtnTxt = isW ? 'Watched' : 'Mark as watched';
      topsHtml += `
<div class="topic" data-kind="${t.kind}" data-title="${esc(t.title.toLowerCase())}">
  <div class="topic-hdr">
    <span class="topic-icon">${icon}</span>
    <div class="topic-info">
      <div class="topic-title">${esc(t.title)}</div>
      <button class="${wBtnCls}" data-tid="${esc(t.id)}" data-mod="${mi}"
        onclick="cwToggleWatched(this,'${esc(c.id)}','${esc(t.id)}')">${wBtnTxt}</button>
    </div>
  </div>
  ${mediaHtml}
</div>`;
    });
    modsHtml += `
<div class="module" id="cmod${mi}">
  <div class="mod-hdr" onclick="toggleMod(${mi})">
    <div class="mod-left">
      <span class="mod-arrow" id="ma${mi}">▶</span>
      <span class="mod-num">M${mi+1}</span>
      <span class="mod-title">${esc(mod.title)}</span>
    </div>
    <div class="mod-right">
      <span class="mod-badge">${mod.topics.length} topics</span>
      <span class="mod-prog" id="cmp${mi}">${modDone}/${mod.topics.length}</span>
    </div>
  </div>
  <div class="mod-body" id="mb${mi}" style="display:none">${topsHtml}</div>
</div>`;
  });
  let metaHtml = '';
  if(c.duration) metaHtml += `<div class="chip">🗓 <span>${esc(c.duration)}</span></div>`;
  if(c.fee)      metaHtml += `<div class="chip">💰 <span>₹${esc(c.fee)}</span></div>`;
  panel.innerHTML = `
<section class="cv-hdr">
  <div class="cv-title">${esc(c.title)}</div>
  <div class="course-meta" style="margin-bottom:10px">${metaHtml}</div>
  <div class="cv-progress">
    <div class="prog-label" style="display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-bottom:5px">
      <span>Watch Progress</span>
      <span id="cvProgLbl">${done} / ${total} watched (${pct}%)</span>
    </div>
    <div class="prog-bar-wrap"><div class="prog-bar-fill" id="cvProgFill" style="width:${pct}%"></div></div>
  </div>
  ${c.link?`<a class="course-link" href="${esc(c.link)}" target="_blank">🔗 Open Course</a>`:''}
</section>
<div class="controls" style="margin-bottom:12px">
  <button class="ctrl-btn" onclick="expandAll()">⬇ Expand All</button>
  <button class="ctrl-btn" onclick="collapseAll()">⬆ Collapse All</button>
  <button class="ctrl-btn" onclick="filterKind('video')">🎬 Videos</button>
  <button class="ctrl-btn" onclick="filterKind('pdf')">📄 PDFs</button>
  <button class="ctrl-btn" onclick="filterKind('all')">🔘 All</button>
</div>
<div class="modules">${modsHtml}</div>`;
  const b0=document.getElementById('mb0'); const a0=document.getElementById('ma0');
  if(b0){b0.style.display='flex';b0.style.flexDirection='column';b0.style.gap='5px';}
  if(a0)a0.classList.add('open');
}

function cwToggleWatched(btn, cid, tid){
  const s = getWatched(cid);
  if(s.has(tid)){s.delete(tid);btn.classList.remove('watched');btn.textContent='Mark as watched';}
  else{s.add(tid);btn.classList.add('watched');btn.textContent='Watched';}
  saveWatched(cid, s);
  const c = COURSES[activeCourse];
  const total = c.n_topics;
  const done  = getWatched(cid).size;
  const pct   = total ? Math.round(done/total*100) : 0;
  const lbl=document.getElementById('cvProgLbl');
  const fill=document.getElementById('cvProgFill');
  if(lbl) lbl.textContent=`${done} / ${total} watched (${pct}%)`;
  if(fill) fill.style.width=pct+'%';
  const modI = btn.dataset.mod;
  const modBtns=[...document.querySelectorAll(`[data-tid][data-mod="${modI}"]`)];
  const modDone=modBtns.filter(b=>getWatched(cid).has(b.dataset.tid)).length;
  const mp=document.getElementById('cmp'+modI);
  if(mp)mp.textContent=`${modDone}/${modBtns.length}`;
  renderList(document.getElementById('cSearch').value);
}

document.addEventListener('DOMContentLoaded', ()=>{
  renderList();
  document.getElementById('cSearch').addEventListener('input', e=>renderList(e.target.value));
});
""".replace("__COURSES_JSON__", json.dumps(js_courses, ensure_ascii=False))

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lawctopus Law School — All Courses</title>
<style>
{_theme_css()}
{SHARED_CSS}
{combined_css}
</style>
</head><body>
<div class="app">
<aside class="c-sidebar">
  <div class="c-logo">📚 LLS <span style="font-size:11px;color:var(--muted);font-weight:400">{n_courses} courses</span></div>
  <div class="c-theme-row">
    {theme_btns}
  </div>
  <div class="c-search-wrap">
    <input id="cSearch" type="text" placeholder="Search courses…">
  </div>
  <div class="c-list" id="courseList"></div>
</aside>
<main class="c-panel" id="panel">
  <div class="welcome">
    <div style="font-size:56px">📚</div>
    <h2>Lawctopus Law School</h2>
    <p>Select a course from the left sidebar to view its modules, watch videos, and track your progress.</p>
    <p style="font-size:12px">{n_courses} courses available · Videos play in-browser · Progress saved locally</p>
  </div>
</main>
</div>
<div id="toast"></div>
<script>
{SHARED_JS}
{combined_js}
</script>
</body></html>"""
