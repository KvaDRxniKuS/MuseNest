#!/usr/bin/env python3
"""
MuseNest launcher (Windows / macOS / Linux).

Usage:
    python start.py
    run.bat / run.sh   (only start this file)

1. Reads update_channel.txt  (stable = main, beta = newest branch)
2. Downloads the branch zip from GitHub (no git required)
3. Overwrites app files; keeps user data/ settings
4. If start.py itself changed, restarts
5. Installs Python deps if missing
6. Starts app.py
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Console-window suppression (0.5.61): under pythonw any console-subsystem
# child (pip here, netstat/taskkill/ffmpeg in app.py) opens a black console
# frame for a split second. Must stay self-contained: core/ may be mid-
# update, so the patch is inlined instead of imported.
if os.name == "nt":
    _orig_popen = subprocess.Popen

    def _popen(*args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        return _orig_popen(*args, **kwargs)

    subprocess.Popen = _popen

REPO_OWNER = "KvaDRxniKuS"
REPO_NAME = "MuseNest"
DEFAULT_BRANCH = "main"
UA = "MuseNest-launcher"

HERE = os.path.dirname(os.path.abspath(__file__))
CHANNEL_FILE = os.path.join(HERE, "update_channel.txt")
SKIP_PREFIXES = (
    "data/config.json",
    "data/library.json",
    "data/tracks.db",
    "data/artists.txt",
    "data/blacklist.txt",
    "data/save_folder.txt",
    "data/cookies.txt",
    "data/update_channel.txt",
    "update_channel.txt",
    "downloads/",
)
SKIP_NAMES = {".git", "__pycache__", ".gitignore"}


def log(msg: str) -> None:
    print(msg, flush=True)


def http_get(url: str, timeout: int = 60) -> bytes:
    req = Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_channel(text: str) -> str:
    val = "stable"
    for line in text.splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or s.startswith("#"):
            continue
        val = s.lower()
    if val in ("beta", "dev", "nightly"):
        return "beta"
    # «main»/«master» are explicit stable wishes — stable.
    return "stable"


def read_channel() -> str:
    # Mirror core/updater.py: the data/ copy (next to config.json, where the
    # user actually edits settings) wins; a root copy is the legacy spot.
    # The old code read ONLY the root file and auto-created a default
    # «stable» there — silently overriding a deliberate data/ «beta», so
    # run.bat pulled main (0.5.50) on every boot while the user believed
    # they were on beta.
    data_file = os.path.join(HERE, "data", "update_channel.txt")
    if not os.path.isfile(data_file) and not os.path.isfile(CHANNEL_FILE):
        with open(CHANNEL_FILE, "w", encoding="utf-8") as f:
            f.write(
                "# MuseNest update channel\n"
                "# stable  - only main\n"
                "# beta    - newest GitHub branch\n"
                "stable\n"
            )
        return "stable"
    for path in (data_file, CHANNEL_FILE):
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    return parse_channel(f.read())
            except OSError:
                break
    return "stable"


def commit_date(sha_or_ref: str) -> tuple[str, datetime]:
    url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/{sha_or_ref}"
    data = json.loads(http_get(url).decode("utf-8"))
    date_s = (
        ((data.get("commit") or {}).get("committer") or {}).get("date")
        or ((data.get("commit") or {}).get("author") or {}).get("date")
        or ""
    )
    try:
        dt = datetime.fromisoformat(date_s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        dt = datetime.min
    return date_s, dt


def newest_branch() -> str:
    url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/branches?per_page=100"
    items = json.loads(http_get(url).decode("utf-8"))
    best_name = ""
    best_dt = datetime.min
    for item in items:
        name = item.get("name") or ""
        if not name:
            continue
        sha = ((item.get("commit") or {}).get("sha")) or name
        try:
            date_s, dt = commit_date(sha)
        except (HTTPError, URLError, json.JSONDecodeError) as e:
            date_s, dt = "?", datetime.min
            log(f"    branch {name}  date error ({e})")
        log(f"    branch {name}  last commit {date_s or '?'}")
        better = dt > best_dt
        if dt == best_dt and name != DEFAULT_BRANCH and best_name == DEFAULT_BRANCH:
            better = True
        if better:
            best_dt = dt
            best_name = name
    if not best_name:
        best_name = DEFAULT_BRANCH
    log(f"[*] Beta branch: {best_name}")
    return best_name


def run_python(script: str) -> None:
    path = os.path.join(HERE, script)
    rc = subprocess.call([sys.executable, path], cwd=HERE)
    sys.exit(rc)


def should_skip(rel: str) -> bool:
    norm = rel.replace("\\", "/").lstrip("./")
    base = os.path.basename(norm)
    if base in SKIP_NAMES or base.endswith(".pyc"):
        return True
    for p in SKIP_PREFIXES:
        if norm == p or norm.startswith(p):
            return True
    return False


def file_digest(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def apply_zip(blob: bytes) -> bool:
    """Extract zip over HERE. Returns True if start.py changed."""
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    if not names:
        raise RuntimeError("empty zip")
    root_prefix = names[0].split("/")[0] + "/"
    start_before = file_digest(os.path.join(HERE, "start.py"))
    updated = 0
    created = 0
    for info in zf.infolist():
        name = info.filename
        if not name.startswith(root_prefix):
            continue
        rel = name[len(root_prefix) :]
        if not rel or rel.endswith("/"):
            continue
        if should_skip(rel):
            continue
        dest = os.path.join(HERE, *rel.split("/"))
        data = zf.read(info)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isfile(dest) and file_digest(dest) == data:
            continue
        existed = os.path.isfile(dest)
        with open(dest, "wb") as f:
            f.write(data)
        if existed:
            updated += 1
            log(f"    updated {rel}")
        else:
            created += 1
            log(f"    downloaded {rel}")
    log(f"[OK] files updated: {updated}, new: {created}")
    start_after = file_digest(os.path.join(HERE, "start.py"))
    return start_before != start_after


def _required_modules(req_path: str | None) -> list[tuple[str, str]]:
    """(package, import-name) pairs parsed from requirements.txt.

    Only the ACTIVE (non-commented) requirements are checked: the optional
    ones (``# zvuk-music``, ``# PySocks``) must stay optional. Inline
    comments, version specifiers, extras and environment markers are
    stripped. Import-name mapping covers the pip-vs-import name mismatches.
    """
    if not req_path or not os.path.isfile(req_path):
        return []
    import_map = {"yt-dlp": "yt_dlp", "zvuk-music": "zvuk_music",
                  "pysocks": "socks", "pillow": "PIL"}
    out = []
    try:
        with open(req_path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()   # inline comments too
                if not line:
                    continue
                pkg = re.split(r"[<>=!~\[;\s]", line, 1)[0].strip()
                if not pkg:
                    continue
                out.append((pkg, import_map.get(pkg.lower(),
                                                pkg.lower().replace("-", "_"))))
    except OSError:
        return []
    return out


def _missing_packages(pairs, importer=None) -> list[tuple[str, str]]:
    """Pairs whose import-name cannot be imported (testable importer hook).

    Any import failure counts — not only ImportError: a package whose
    backend blows up on import (pystray without a display, broken native
    deps) is unusable and pip is the best repair attempt anyway.
    """
    if importer is None:
        importer = __import__
    missing = []
    for _pkg, mod in pairs:
        try:
            importer(mod)
        except Exception:
            missing.append((_pkg, mod))
    return missing


def ensure_deps() -> None:
    req = os.path.join(HERE, "requirements.txt")
    pairs = _required_modules(req)
    if not pairs:
        # No requirements.txt at hand: the hard minimum, still mutagen-aware.
        pairs = [("flask>=3.0", "flask"), ("requests>=2.31", "requests"),
                 ("yt-dlp>=2024.1.0", "yt_dlp"), ("mutagen>=1.47", "mutagen")]
    missing = _missing_packages(pairs)
    if missing:
        log("[*] Installing packages: "
            + ", ".join(pkg for pkg, _m in missing))
        cmd = [sys.executable, "-m", "pip", "install", "--user"]
        if os.path.isfile(req):
            cmd += ["-r", req]
        else:
            cmd += [pkg for pkg, _m in missing]
        r = subprocess.run(cmd)
        if r.returncode != 0:
            log("[!] pip install failed — try: python -m pip install -r requirements.txt")
        else:
            log("[OK] Packages installed")
    else:
        log("[OK] Python packages present")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        log(f"[OK] ffmpeg: {ffmpeg}")
    else:
        log("[!] ffmpeg not found — MP3 conversion will fail until it is on PATH")


def auto_update() -> None:
    channel = read_channel()
    log(f"[*] Channel: {channel}  ({CHANNEL_FILE})")
    try:
        if channel == "beta":
            log("[*] Looking up newest branch...")
            branch = newest_branch()
        else:
            branch = DEFAULT_BRANCH
    except (HTTPError, URLError, json.JSONDecodeError) as e:
        log(f"[!] Cannot list branches ({e}) — skip update")
        return

    zip_url = f"https://codeload.github.com/{REPO_OWNER}/{REPO_NAME}/zip/refs/heads/{branch}"
    log(f"[*] Downloading {REPO_OWNER}/{REPO_NAME}@{branch}")
    try:
        blob = http_get(zip_url, timeout=120)
    except (HTTPError, URLError) as e:
        log(f"[!] Download failed ({e}) — using local files")
        return

    try:
        self_changed = apply_zip(blob)
    except Exception as e:
        log(f"[!] Extract failed ({e}) — using local files")
        return

    if self_changed:
        log("[*] start.py updated — restarting...")
        os.execv(sys.executable, [sys.executable, os.path.join(HERE, "start.py")])


def start_app() -> None:
    app = os.path.join(HERE, "app.py")
    if not os.path.isfile(app):
        log("[!] app.py missing after update")
        sys.exit(1)
    log("[*] Starting MuseNest...")
    os.execv(sys.executable, [sys.executable, app])


def main() -> None:
    os.chdir(HERE)
    log("MuseNest launcher")
    log("-----------------")
    log(f"Folder: {HERE}")
    log(f"Python: {sys.version.split()[0]}  ({sys.executable})")
    log("")
    auto_update()
    log("")
    ensure_deps()
    log("")
    start_app()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
