"""Filesystem helpers: safe path resolution, naming, listing and zipping."""
from __future__ import annotations

import mimetypes
import os
import re
import shutil
import stat
import sys
import zipfile
from pathlib import Path

for _ext, _type in {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg",
    ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac", ".webp": "image/webp",
    ".avif": "image/avif", ".svg": "image/svg+xml", ".pdf": "application/pdf",
}.items():
    mimetypes.add_type(_type, _ext)

KIND_EXTS = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".avif", ".ico"},
    "video": {".mp4", ".m4v", ".webm", ".ogv", ".mov", ".mkv"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".oga", ".opus", ".flac"},
    "pdf": {".pdf"},
    "text": {".txt", ".md", ".log", ".csv", ".tsv", ".json", ".xml", ".yml", ".yaml", ".ini",
             ".conf", ".cfg", ".toml", ".env", ".py", ".js", ".ts", ".css", ".html", ".htm",
             ".sh", ".bat", ".ps1", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs",
             ".rb", ".php", ".sql", ".srt", ".vtt"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"},
}
EXT_KIND = {ext: kind for kind, exts in KIND_EXTS.items() for ext in exts}
PREVIEW_KINDS = {"image", "video", "audio", "pdf", "text"}
ICONS = {"dir": "📁", "image": "🖼️", "video": "🎬", "audio": "🎵", "pdf": "📕",
         "text": "📄", "archive": "🗜️", "file": "📦"}
# Already-compressed formats are stored as-is in ZIPs (much faster, no size gain anyway).
NO_COMPRESS_EXTS = (KIND_EXTS["video"] | KIND_EXTS["audio"] | KIND_EXTS["archive"]
                    | {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".pdf", ".docx", ".xlsx", ".pptx"})

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def file_kind(name: str) -> str:
    return EXT_KIND.get(Path(name).suffix.lower(), "file")


def sanitize_name(name: str | None) -> str | None:
    """Return a filesystem-safe single path component, or None if unusable."""
    name = _INVALID_CHARS.sub("_", name or "").strip().rstrip(". ")
    if not name or name in {".", ".."}:
        return None
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    return name[:255]


def resolve_under(root: Path, rel: str | None) -> Path | None:
    """Resolve a user-supplied relative path; return None if it escapes root."""
    rel = (rel or "").replace("\\", "/").strip("/")
    if "\x00" in rel or (os.name == "nt" and ":" in rel):
        return None
    target = (root / rel).resolve() if rel else root
    if target != root and root not in target.parents:
        return None
    return target


def unique_path(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem, suffix = os.path.splitext(name)
    for i in range(1, 10000):
        candidate = directory / f"{stem} ({i}){suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(name)


def _make_writable_and_retry(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_make_writable_and_retry)
        else:
            shutil.rmtree(path, onerror=_make_writable_and_retry)
    else:
        path.unlink()


def list_dir(directory: Path, root: Path, sort: str = "name", order: str = "asc") -> list[dict]:
    base_rel = "" if directory == root else directory.relative_to(root).as_posix()
    entries = []
    with os.scandir(directory) as it:
        for e in it:
            try:
                is_dir = e.is_dir()
                st = e.stat()
            except OSError:
                continue
            kind = "dir" if is_dir else file_kind(e.name)
            entries.append({
                "name": e.name,
                "rel": f"{base_rel}/{e.name}" if base_rel else e.name,
                "is_dir": is_dir,
                "size": 0 if is_dir else st.st_size,
                "mtime": st.st_mtime,
                "kind": kind,
                "icon": ICONS[kind],
            })
    keys = {"name": lambda x: x["name"].casefold(), "size": lambda x: x["size"],
            "date": lambda x: x["mtime"], "type": lambda x: (x["kind"], x["name"].casefold())}
    entries.sort(key=keys.get(sort, keys["name"]), reverse=(order == "desc"))
    entries.sort(key=lambda x: not x["is_dir"])  # stable: folders first
    return entries


def _compress_type(name: str) -> int:
    return zipfile.ZIP_STORED if Path(name).suffix.lower() in NO_COMPRESS_EXTS else zipfile.ZIP_DEFLATED


def write_zip(zip_path: Path, items: list[Path]) -> None:
    with zipfile.ZipFile(zip_path, "w", allowZip64=True) as zf:
        for item in items:
            arc_root = item.name or "files"
            if not item.is_dir():
                zf.write(item, arc_root, compress_type=_compress_type(item.name))
                continue
            for dirpath, dirnames, filenames in os.walk(item):
                base = Path(arc_root) / Path(dirpath).relative_to(item)
                if not dirnames and not filenames:
                    zf.writestr(base.as_posix() + "/", "")
                for fname in filenames:
                    fpath = Path(dirpath) / fname
                    if fpath.is_symlink():
                        continue
                    zf.write(fpath, (base / fname).as_posix(), compress_type=_compress_type(fname))
