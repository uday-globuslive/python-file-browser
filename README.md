# 🗂️ Flask File Browser

A self-hosted file browser written in Python/Flask. It uses login authentication, and you set up users in a `.env` file.
You can upload any file type: videos, images, documents and archives, including whole folders. You can stream videos in the browser and share files with expiring public links.

---

## ✨ Features

| Area | What you get |
|---|---|
| **Authentication** | Login page. Admins and users are set in `.env`. Plain-text or hashed passwords. Login lockout after repeated failures. CSRF protection. Sessions are invalidated when a password changes. |
| **Roles** | **admin**: full control and an activity log. **user**: browse, upload, create folders, download and share. Rename/move/delete is admin-only unless `USERS_CAN_MODIFY=true`. |
| **Private folders** (optional) | `PRIVATE_USER_FOLDERS=true` gives each user their own folder. Admins can see everything. |
| **Uploads** | Any file type, multiple files, **whole folders**, drag & drop anywhere on the page. Uploads are **chunked and resumable**, so large videos survive tunnels and flaky connections. Each upload shows progress and speed. If a name already exists, the new file gets a suffix like ` (1)` instead of overwriting. |
| **Preview** | Images (gallery with ← →), **video streaming with seeking** (HTTP range requests), audio, PDF and text/code files. |
| **File management** | New folder, rename, move, delete, multi-select, bulk delete/move. |
| **Downloads** | Single files, or folders and selections as a **ZIP**. |
| **Share links** | Public links for a file or folder that expire after 1 hour, 1 day, 7 days or 30 days. No login needed to use them. |
| **UI** | List or grid (thumbnail) view, sort, instant filter, recursive search, breadcrumbs, disk-space indicator, dark mode (follows your OS), works on mobile. |
| **Ops** | Activity log (`logs/activity.log`, viewable by admins in the UI), production WSGI server (waitress), cleanup of stale temporary files. |

---

## 1. Setup (Windows)

```powershell
cd C:\Users\adminuser\Desktop\sample-filebrowser

# create a virtual environment and install the dependencies
& "C:\Program Files\Python315\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# create your config
Copy-Item .env.example .env
notepad .env
```

> On macOS/Linux: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env`

### Configure users in `.env`

```ini
ADMIN_USERS='admin:SuperSecret-Admin-Pass'
USERS='alice:Alice-Pass-123,bob:Bob-Pass-456'
SECRET_KEY=<paste output of: python -c "import secrets; print(secrets.token_hex(32))">
```

* Format: `username:password`, with commas between users. **Passwords can't contain commas.**
* Usernames may contain letters, digits and `_ . @ -`.
* If the same username appears in both lists, it's treated as an admin.
* **Recommended: use hashed passwords** so plain-text passwords aren't stored in `.env`:
  ```powershell
  .\.venv\Scripts\python.exe app.py hash-password
  ```
  Paste the output in place of the password, and keep the whole value in **single quotes**:
  `ADMIN_USERS='admin:scrypt:32768:8:1$Xyz...$abc...'`
* Restart the app after you edit `.env`. Users with changed passwords are logged out automatically.

`.env.example` explains every other setting: storage folder, upload limit, permissions, share links and so on.

## 2. Run

```powershell
.\.venv\Scripts\python.exe app.py
```

Then open **http://127.0.0.1:5000** and sign in. When it starts, the app prints the `storage:` folder it is using.

### Where are uploaded files saved?

Every upload is saved on the server in the folder set by **`STORAGE_DIR` in `.env`**:

```ini
STORAGE_DIR=C:\Users\adminuser\Desktop\sample-filebrowser\storage   # default
# STORAGE_DIR=D:\Shared                                             # or any other folder/drive
```

* Files keep their original names and folder structure, so you can open them directly in Windows Explorer.
* Anything you copy into that folder from the server also shows up in the web UI.
* With `PRIVATE_USER_FOLDERS=true`, each normal user's files are saved in `STORAGE_DIR\<username>\`.
* Relative paths, for example `STORAGE_DIR=storage`, are resolved relative to the project folder. The folder is created automatically if it doesn't exist.
* Restart the app after changing `STORAGE_DIR`. Existing files aren't moved automatically.

* To also allow access from other devices on your Wi-Fi/LAN, set `HOST=0.0.0.0` and open `http://<your-PC-IP>:5000`. Windows Firewall will ask for permission.

---

## 3. Access it from the internet (free)

The app listens on your PC. A **tunnel** service gives it a public **HTTPS** URL without router or port-forwarding changes. Keep `HOST=127.0.0.1`, because the tunnel connects locally.

### Option A: ngrok (free account)

1. **Sign up** (free): https://dashboard.ngrok.com/signup
2. **Install ngrok**, either:
   ```powershell
   winget install ngrok.ngrok
   ```
   or download the ZIP from https://ngrok.com/download, extract `ngrok.exe` and run it from that folder.
3. **Add your authtoken.** Copy it from https://dashboard.ngrok.com/get-started/your-authtoken:
   ```powershell
   ngrok config add-authtoken <YOUR_TOKEN>
   ```
4. **Start the file browser** in one terminal:
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```
5. **Start the tunnel** in a second terminal:
   ```powershell
   ngrok http 5000
   ```
   ngrok shows a line like:
   ```
   Forwarding  https://abcd-12-34-56-78.ngrok-free.app -> http://localhost:5000
   ```
   Open that `https://…ngrok-free.app` URL from any device, anywhere. 🎉
6. **(Optional) Use a fixed URL.** Every free account gets one static domain. Claim it at https://dashboard.ngrok.com/domains, then:
   ```powershell
   ngrok http --url=your-name.ngrok-free.app 5000
   ```

**Notes about ngrok's free plan**
* The first time someone visits, ngrok shows a "You are about to visit…" warning page. Click **Visit Site** to continue.
* The free plan has a **monthly data-transfer limit**, and streaming videos uses data quickly. Check your usage in the ngrok dashboard.
* The URL changes every time you restart ngrok, unless you use the static domain from step 6.

### Option B: Cloudflare Quick Tunnel (free, no account, no bandwidth cap)

```powershell
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:5000
```
It prints a URL like `https://random-words.trycloudflare.com`. Open it from anywhere.
Cloudflare limits request size to about 100 MB, but that doesn't affect uploads. The app uploads in 8 MB chunks, so files of any size work.
The URL changes on each run. For a permanent URL, set up a named tunnel with a free Cloudflare account and your own domain.

### Option C: Tailscale (private access for your own devices)

If only you and your devices need access, install https://tailscale.com on your PC and phone/laptop. Then set `HOST=0.0.0.0` and open `http://<pc-tailscale-ip>:5000`. Nothing is exposed to the public internet.

### Recommended settings when exposing to the internet

```ini
BEHIND_PROXY=true         # default; correct client IPs and https share links behind ngrok/cloudflared
SECURE_COOKIES=true       # only if you ALWAYS use the https tunnel URL (login over plain http://127.0.0.1 will then not work)
SECRET_KEY=<long random>  # required; otherwise sessions and links reset on every restart
```
* Use **strong passwords**, preferably hashed ones. The URL is public, so anyone can reach the login page.
* Turn on `PRIVATE_USER_FOLDERS=true` if users shouldn't see each other's files.
* Share links can't be revoked one by one. To revoke **all** of them, change `SECRET_KEY` (this also logs everyone out) or remove the user who created them.
* Stop the tunnel (Ctrl+C) when you don't need remote access.

---

## 4. Keep it running (optional)

To start both processes with one double-click, create `start.bat`:
```bat
@echo off
cd /d %~dp0
start "File Browser" .venv\Scripts\python.exe app.py
start "ngrok" ngrok http 5000
```

---

## 5. Troubleshooting

| Problem | Fix |
|---|---|
| `Config error: no users configured` | `.env` is missing, or `ADMIN_USERS`/`USERS` are empty. Copy `.env.example` to `.env`. |
| Logged out after every restart | Set a fixed `SECRET_KEY` in `.env`. |
| "Too many failed attempts" | Wait `LOGIN_LOCKOUT_MINUTES` (default 15), or restart the app. |
| Login works locally but not via ngrok, or the reverse | Check `SECURE_COOKIES`. With `true`, login only works over https. |
| Video won't play in the preview | The browser doesn't support the codec. MP4 (H.264/AAC) and WebM work everywhere. MKV/MOV/HEVC may not. Use **Download** instead. |
| Upload fails with a size error | Increase `MAX_UPLOAD_MB` (0 = unlimited) and check free disk space. |
| "Invalid or missing security token" | The page is stale. Reload it. |

## Project structure

```
app.py            Flask app: routes, auth, API, server entry point
config.py         Loads and validates settings from .env
fsutil.py         Safe path handling, listing, zipping
templates/        Jinja2 HTML templates (login, browser, share, error)
static/           app.js (UI, chunked uploads, preview) and style.css
.env.example      Configuration template — copy to .env
requirements.txt  Flask, python-dotenv, waitress
```
