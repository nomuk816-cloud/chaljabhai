# Ultra Media Bot + Lawctopus Law School

A Telegram bot that downloads videos/audio from any URL and extracts Lawctopus Law School course content.

## Deploy to Railway

### 1. Create a Railway project

Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**  
(or drag-and-drop this folder using the Railway CLI)

### 2. Set environment variables

In your Railway project → **Variables** tab, add:

| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | ✅ Yes | Your bot token from [@BotFather](https://t.me/BotFather) |
| `AUTH_USER_ID` | ✅ Yes | Your Telegram user ID (get from [@userinfobot](https://t.me/userinfobot)) |
| `PYRO_API_ID` | Optional | Telegram API ID from [my.telegram.org](https://my.telegram.org/apps) — needed for >50 MB uploads |
| `PYRO_API_HASH` | Optional | Telegram API Hash from [my.telegram.org](https://my.telegram.org/apps) |

### 3. Deploy

Railway will auto-detect Python and install dependencies. The bot starts automatically.

---

## Bot Commands

| Command | Description |
|---|---|
| `/start` | Home menu |
| `/extract` | Browse & extract Lawctopus courses |
| `/combine` | Build offline HTML library (all courses) |
| `/search` | Search courses |
| `/change` | Browse The Legal School courses |
| `/download <url>` | Download video |
| `/audio <url>` | Download audio (MP3) |
| `/info <url>` | Get video info before downloading |
| `/generate` | Scan a Telegram group → offline HTML |
| `/stop` | Stop current download/extraction |
| `/pause` / `/resume` | Pause/resume active download |
| `/history` | Last 10 downloads |
| `/stats` | Total stats |
| `/status` | Bot status |

---

## Notes

- **File size limits**: Without Pyrogram credentials, uploads are capped at 49 MB. Set `PYRO_API_ID` + `PYRO_API_HASH` to unlock 2 GB uploads via MTProto.
- **Downloads** use `/tmp` which is ephemeral on Railway — files are deleted after upload (by design).
- **History** is stored in `/tmp/dl_history.json` — it resets on restart. Use Railway Volumes if you need persistence.
- ffmpeg is installed via nixpacks for video merging.
