"""Flask file browser with env-configured authentication."""
from __future__ import annotations

import getpass
import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, abort, g, jsonify, redirect, render_template, request, send_file, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import config as C
from fsutil import (ICONS, PREVIEW_KINDS, file_kind, list_dir, remove_path, resolve_under,
                    sanitize_name, unique_path, write_zip)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=C.SECRET_KEY,
    MAX_CONTENT_LENGTH=C.CHUNK_BYTES + 2 * 1024 * 1024,  # uploads are chunked
    SESSION_COOKIE_NAME="fb_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=C.SECURE_COOKIES,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=C.SESSION_HOURS),
)
if C.BEHIND_PROXY:
    # Trust one proxy hop (ngrok / cloudflared) for client IP, scheme and host.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

share_serializer = URLSafeSerializer(C.SECRET_KEY, salt="share-link")
SHARE_HOURS = {1, 24, 168, 720}
PAGE_CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-src 'self'; "
            "object-src 'none'; base-uri 'self'; form-action 'self'")
FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'"
UPLOAD_ID_RE = re.compile(r"[a-f0-9]{32}")

# ---------------------------------------------------------------- logging
activity = logging.getLogger("filebrowser.activity")
activity.setLevel(logging.INFO)
activity.propagate = False
_handler = RotatingFileHandler(C.LOG_DIR / "activity.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
activity.addHandler(_handler)


def log_event(action: str, detail: str = "") -> None:
    activity.info("%-12s user=%s ip=%s %s", action, g.get("user") or "-", request.remote_addr, detail)


# ---------------------------------------------------------------- auth
_DUMMY_HASH = generate_password_hash(secrets.token_hex(8))
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


def _recent_failures(ip: str) -> list[float]:
    cutoff = time.time() - C.LOGIN_LOCKOUT_MINUTES * 60
    attempts = [t for t in _failures.get(ip, []) if t > cutoff]
    _failures[ip] = attempts
    return attempts


def is_locked_out(ip: str) -> bool:
    with _failures_lock:
        return len(_recent_failures(ip)) >= C.LOGIN_MAX_ATTEMPTS


def record_failure(ip: str) -> None:
    with _failures_lock:
        _recent_failures(ip).append(time.time())


def clear_failures(ip: str) -> None:
    with _failures_lock:
        _failures.pop(ip, None)


def verify_password(username: str, password: str) -> bool:
    user = C.USERS.get(username)
    stored = user["password"] if user else _DUMMY_HASH
    if stored.startswith(("pbkdf2:", "scrypt:")):
        ok = check_password_hash(stored, password)
    else:
        ok = hmac.compare_digest(stored.encode(), password.encode())
    return bool(user) and ok


def session_version(username: str) -> str:
    """Changes when the user's password changes, which invalidates old sessions."""
    stored = C.USERS[username]["password"]
    return hmac.new(C.SECRET_KEY.encode(), f"{username}\0{stored}".encode(), hashlib.sha256).hexdigest()[:24]


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf() -> None:
    expected = session.get("csrf", "")
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        abort(400, "Invalid or missing security token. Reload the page and try again.")


def wants_json() -> bool:
    return request.path.startswith(("/api/", "/admin/"))


def is_admin() -> bool:
    return g.get("role") == "admin"


def can_modify() -> bool:
    return is_admin() or C.USERS_CAN_MODIFY


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not g.user:
            if wants_json():
                return jsonify(error="Your session has expired. Please log in again."), 401
            return redirect(url_for("login", next=request.full_path if request.query_string else request.path))
        if request.method == "POST":
            check_csrf()
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not is_admin():
            abort(403, "Admins only.")
        return view(*args, **kwargs)
    return wrapper


def require_modify() -> None:
    if not can_modify():
        abort(403, "You don't have permission to rename, move or delete items.")


@app.before_request
def load_user():
    g.user = g.role = None
    name = session.get("user")
    if name and name in C.USERS and hmac.compare_digest(session.get("ver", ""), session_version(name)):
        g.user, g.role = name, C.USERS[name]["role"]
    elif name:
        session.clear()


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if resp.mimetype == "text/html":
        resp.headers.setdefault("Content-Security-Policy", PAGE_CSP)
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.errorhandler(HTTPException)
def handle_http_error(e: HTTPException):
    if e.code == 413:
        e.description = "Upload chunk too large."
    if wants_json():
        return jsonify(error=e.description), e.code
    return render_template("error.html", code=e.code, message=e.description), e.code


# ---------------------------------------------------------------- template helpers
@app.template_filter("filesize")
def filesize(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return ""


@app.template_filter("datetime")
def format_datetime(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


@app.context_processor
def inject_globals():
    return {"app_title": C.APP_TITLE, "csrf_token": csrf_token, "user": g.get("user"),
            "role": g.get("role"), "can_modify": g.get("user") and can_modify(),
            "share_enabled": C.SHARE_LINKS_ENABLED}


# ---------------------------------------------------------------- path helpers
def user_root() -> Path:
    if C.PRIVATE_USER_FOLDERS and not is_admin():
        root = C.STORAGE_DIR / g.user
        root.mkdir(parents=True, exist_ok=True)
        return root.resolve()
    return C.STORAGE_DIR


def resolve(rel: str | None, *, must_exist: bool = True, kind: str | None = None) -> Path:
    root = user_root()
    target = resolve_under(root, rel)
    if target is None:
        abort(403, "Access denied.")
    if must_exist and not target.exists():
        abort(404, "File or folder not found.")
    if kind == "dir" and not target.is_dir():
        abort(400, "Not a folder.")
    if kind == "file" and not target.is_file():
        abort(400, "Not a file.")
    return target


def rel_of(path: Path) -> str:
    root = user_root()
    return "" if path == root else path.relative_to(root).as_posix()


def json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def path_list(value) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        abort(400, "No items selected.")
    return value


def serve_file(path: Path, download: bool = False):
    kind = file_kind(path.name)
    if download or kind not in PREVIEW_KINDS:
        return send_file(path, as_attachment=True, download_name=path.name, conditional=True)
    mimetype = "text/plain; charset=utf-8" if kind == "text" else None
    resp = send_file(path, mimetype=mimetype, download_name=path.name, conditional=True)
    if kind != "pdf":  # browsers' PDF viewers don't work inside a sandboxed CSP
        resp.headers["Content-Security-Policy"] = FILE_CSP
    return resp


def zip_response(items: list[Path], download_name: str):
    fd, tmp_name = tempfile.mkstemp(suffix=".zip", dir=C.TMP_DIR)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        write_zip(tmp, items)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    resp = send_file(tmp, as_attachment=True, download_name=download_name, mimetype="application/zip")
    resp.call_on_close(lambda: tmp.unlink(missing_ok=True))
    return resp


# ---------------------------------------------------------------- pages
def safe_next() -> str:
    nxt = request.values.get("next", "")
    if nxt.startswith("/") and not nxt.startswith(("//", "/\\")):
        return nxt
    return url_for("browse")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(safe_next())
    error, status = None, 200
    if request.method == "POST":
        check_csrf()
        ip = request.remote_addr or "?"
        username = request.form.get("username", "").strip()
        if is_locked_out(ip):
            error, status = f"Too many failed attempts. Try again in {C.LOGIN_LOCKOUT_MINUTES} minutes.", 429
        elif verify_password(username, request.form.get("password", "")):
            clear_failures(ip)
            next_url = safe_next()
            session.clear()
            session.permanent = True
            session["user"], session["ver"] = username, session_version(username)
            g.user = username
            log_event("login")
            return redirect(next_url)
        else:
            record_failure(ip)
            log_event("login_fail", f"username={username!r}")
            error, status = "Invalid username or password.", 401
    return render_template("login.html", error=error, next=request.values.get("next", "")), status


@app.post("/logout")
@login_required
def logout():
    log_event("logout")
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
def index():
    return redirect(url_for("browse"))


@app.get("/browse/", defaults={"subpath": ""})
@app.get("/browse/<path:subpath>")
@login_required
def browse(subpath: str):
    directory = resolve(subpath)
    if directory.is_file():
        return redirect(url_for("file", rel=rel_of(directory)))
    current = rel_of(directory)
    sort = request.args.get("sort", "name")
    order = "desc" if request.args.get("order") == "desc" else "asc"
    try:
        entries = list_dir(directory, user_root(), sort, order)
    except PermissionError:
        abort(403, "The server cannot read this folder.")
    crumbs, acc = [("Home", "")], []
    for part in current.split("/") if current else []:
        acc.append(part)
        crumbs.append((part, "/".join(acc)))
    return render_template(
        "browse.html", entries=entries, current=current, crumbs=crumbs, sort=sort, order=order,
        disk=shutil.disk_usage(C.STORAGE_DIR), chunk_bytes=C.CHUNK_BYTES, max_upload=C.MAX_UPLOAD_BYTES,
        file_count=sum(not e["is_dir"] for e in entries), total_size=sum(e["size"] for e in entries),
    )


@app.get("/file/<path:rel>")
@login_required
def file(rel: str):
    path = resolve(rel, kind="file")
    download = request.args.get("download") == "1"
    if download:
        log_event("download", rel)
    return serve_file(path, download)


@app.post("/zip")
@login_required
def download_zip():
    items = [resolve(r) for r in request.form.getlist("paths")]
    if not items:
        abort(400, "No items selected.")
    if len(items) == 1:
        name = items[0].name or "files"
    else:
        name = resolve(request.form.get("base", ""), kind="dir").name or "files"
    log_event("zip", ", ".join(rel_of(i) or "/" for i in items))
    return zip_response(items, f"{name}.zip")


# ---------------------------------------------------------------- API
@app.post("/api/upload")
@login_required
def api_upload():
    """Chunked, resumable upload. Client sends chunks in order with their byte offset."""
    form = request.form
    upload_id = form.get("upload_id", "")
    if not UPLOAD_ID_RE.fullmatch(upload_id):
        abort(400, "Invalid upload id.")
    try:
        offset, total = int(form.get("offset", "")), int(form.get("total", ""))
    except ValueError:
        abort(400, "Invalid offset/size.")
    if total < 0 or offset < 0:
        abort(400, "Invalid offset/size.")
    if C.MAX_UPLOAD_BYTES and total > C.MAX_UPLOAD_BYTES:
        abort(400, f"File is larger than the {C.MAX_UPLOAD_BYTES // 1048576} MB limit.")
    parts = [sanitize_name(p) for p in form.get("relpath", "").replace("\\", "/").split("/") if p.strip()]
    if not parts or None in parts:
        abort(400, "Invalid file name.")
    dest_dir = resolve(form.get("dest", ""), kind="dir")
    chunk = request.files.get("chunk")
    if chunk is None:
        abort(400, "Missing file data.")

    tmp = C.TMP_DIR / f"{g.user}-{upload_id}.part"
    current = tmp.stat().st_size if tmp.exists() else 0
    if offset != current:
        return jsonify(error="Offset mismatch", offset=current), 409
    with open(tmp, "ab") as fh:
        shutil.copyfileobj(chunk.stream, fh, 1024 * 1024)
    size = tmp.stat().st_size
    if size > total:
        tmp.unlink(missing_ok=True)
        abort(400, "Received more data than expected; upload aborted.")
    if size < total:
        return jsonify(done=False, offset=size)

    # Each part is sanitized (no separators, no "."/".."), so this stays inside dest_dir.
    target_dir = dest_dir.joinpath(*parts[:-1])
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        final = unique_path(target_dir, parts[-1])
        os.replace(tmp, final)
    except (OSError, FileExistsError) as exc:
        tmp.unlink(missing_ok=True)
        abort(409, f"Could not save file: {getattr(exc, 'strerror', None) or exc}")
    log_event("upload", f"{rel_of(final)} ({size} bytes)")
    return jsonify(done=True, name=final.name, path=rel_of(final))


@app.post("/api/mkdir")
@login_required
def api_mkdir():
    data = json_body()
    parent = resolve(data.get("path", ""), kind="dir")
    name = sanitize_name(data.get("name"))
    if not name:
        abort(400, "Invalid folder name.")
    target = parent / name
    if target.exists():
        abort(409, f'"{name}" already exists.')
    target.mkdir()
    log_event("mkdir", rel_of(target))
    return jsonify(ok=True, path=rel_of(target))


@app.post("/api/rename")
@login_required
def api_rename():
    require_modify()
    data = json_body()
    src = resolve(data.get("path"))
    if src == user_root():
        abort(400, "Cannot rename the root folder.")
    name = sanitize_name(data.get("name"))
    if not name:
        abort(400, "Invalid name.")
    target = src.parent / name
    if target.exists() and target != src:
        abort(409, f'"{name}" already exists.')
    old_rel = rel_of(src)
    src.rename(target)
    log_event("rename", f"{old_rel} -> {rel_of(target)}")
    return jsonify(ok=True, path=rel_of(target))


@app.post("/api/move")
@login_required
def api_move():
    require_modify()
    data = json_body()
    dest = resolve(data.get("dest", ""), kind="dir")
    root, moved, errors = user_root(), 0, []
    for rel in path_list(data.get("paths")):
        src = resolve(rel)
        if src == root or src.parent == dest:
            continue
        if src == dest or src in dest.parents:
            errors.append(f"{src.name}: cannot move a folder into itself")
            continue
        try:
            target = unique_path(dest, src.name)
            shutil.move(str(src), str(target))
            moved += 1
            log_event("move", f"{rel} -> {rel_of(target)}")
        except (OSError, FileExistsError) as exc:
            errors.append(f"{src.name}: {getattr(exc, 'strerror', None) or exc}")
    return jsonify(moved=moved, errors=errors)


@app.post("/api/delete")
@login_required
def api_delete():
    require_modify()
    root, deleted, errors = user_root(), 0, []
    for rel in path_list(json_body().get("paths")):
        path = resolve(rel)
        if path == root:
            errors.append("Cannot delete the root folder")
            continue
        try:
            remove_path(path)
            deleted += 1
            log_event("delete", rel)
        except OSError as exc:
            errors.append(f"{path.name}: {exc.strerror or exc}")
    return jsonify(deleted=deleted, errors=errors)


@app.get("/api/search")
@login_required
def api_search():
    query = request.args.get("q", "").strip().casefold()
    if len(query) < 2:
        abort(400, "Type at least 2 characters.")
    start = resolve(request.args.get("path", ""), kind="dir")
    results, truncated, deadline = [], False, time.monotonic() + 8
    for dirpath, dirnames, filenames in os.walk(start):
        for name, is_dir in [(d, True) for d in dirnames] + [(f, False) for f in filenames]:
            if query not in name.casefold():
                continue
            path = Path(dirpath) / name
            rel = rel_of(path)
            kind = "dir" if is_dir else file_kind(name)
            results.append({
                "name": name, "rel": rel, "is_dir": is_dir, "kind": kind, "icon": ICONS[kind],
                "parent": rel_of(path.parent),
                "url": url_for("browse", subpath=rel) if is_dir else url_for("file", rel=rel),
                "parent_url": url_for("browse", subpath=rel_of(path.parent)),
            })
        if len(results) >= 300 or time.monotonic() > deadline:
            truncated = True
            break
    return jsonify(results=results[:300], truncated=truncated)


@app.post("/api/share")
@login_required
def api_share():
    if not C.SHARE_LINKS_ENABLED:
        abort(403, "Share links are disabled.")
    data = json_body()
    path = resolve(data.get("path"))
    try:
        hours = int(data.get("hours", 24))
    except (TypeError, ValueError):
        hours = 0
    if hours not in SHARE_HOURS:
        abort(400, "Invalid expiry.")
    expires = int(time.time() + hours * 3600)
    token = share_serializer.dumps({"p": path.relative_to(C.STORAGE_DIR).as_posix(), "u": g.user, "e": expires})
    log_event("share", f"{rel_of(path)} ({hours}h)")
    return jsonify(url=url_for("shared", token=token, _external=True), expires=expires)


@app.get("/admin/activity")
@login_required
@admin_required
def admin_activity():
    log_file = C.LOG_DIR / "activity.log"
    lines: deque[str] = deque(maxlen=500)
    if log_file.exists():
        with open(log_file, encoding="utf-8", errors="replace") as fh:
            lines.extend(line.rstrip("\n") for line in fh)
    return jsonify(lines=list(reversed(lines)))


# ---------------------------------------------------------------- public share links
def load_share(token: str) -> tuple[Path, dict]:
    if not C.SHARE_LINKS_ENABLED:
        abort(404, "Not found.")
    try:
        data = share_serializer.loads(token)
    except BadSignature:
        abort(404, "This share link is invalid.")
    if data.get("e", 0) < time.time():
        abort(410, "This share link has expired.")
    if data.get("u") not in C.USERS:
        abort(410, "This share link has been revoked.")
    path = resolve_under(C.STORAGE_DIR, data.get("p"))
    if path is None or not path.exists():
        abort(404, "The shared item no longer exists.")
    return path, data


@app.get("/s/<token>")
def shared(token: str):
    path, data = load_share(token)
    if path.is_dir():
        return zip_response([path], f"{path.name or 'files'}.zip")
    return render_template("shared.html", name=path.name, size=path.stat().st_size, kind=file_kind(path.name),
                           raw_url=url_for("shared_raw", token=token), shared_by=data["u"],
                           expires=datetime.fromtimestamp(data["e"]).strftime("%Y-%m-%d %H:%M"))


@app.get("/s/<token>/raw")
def shared_raw(token: str):
    path, _ = load_share(token)
    if not path.is_file():
        abort(400, "Not a file.")
    return serve_file(path, request.args.get("download") == "1")


# ---------------------------------------------------------------- housekeeping & entry point
def cleanup_tmp(max_age_hours: float = 24) -> None:
    cutoff = time.time() - max_age_hours * 3600
    for item in C.TMP_DIR.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def _cleanup_loop() -> None:
    while True:
        cleanup_tmp()
        time.sleep(3600)


def main() -> None:
    if sys.argv[1:2] == ["hash-password"]:
        password = getpass.getpass("Password to hash: ")
        if password != getpass.getpass("Repeat password: "):
            raise SystemExit("Passwords do not match.")
        print(generate_password_hash(password))
        return

    threading.Thread(target=_cleanup_loop, daemon=True).start()
    admins = [u for u, v in C.USERS.items() if v["role"] == "admin"]
    print(f"{C.APP_TITLE} running on http://{C.HOST}:{C.PORT}")
    print(f"  storage: {C.STORAGE_DIR}")
    print(f"  users:   {len(C.USERS)} ({len(admins)} admin)")
    try:
        from waitress import serve
    except ImportError:
        print("waitress not installed - using Flask's development server")
        app.run(host=C.HOST, port=C.PORT, threaded=True)
        return
    serve(app, host=C.HOST, port=C.PORT, threads=C.THREADS, channel_timeout=600, ident="filebrowser")


if __name__ == "__main__":
    main()
