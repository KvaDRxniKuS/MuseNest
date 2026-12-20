"""In-app auto-update: check, download, apply and restart on the scan timer.

The launcher (start.py) updates at boot; this module lets the RUNNING app
pick up a new version the same way: the scan scheduler calls
:func:`check_and_apply` right before the periodic re-scan («сперва
обновление, потом скан»). A new version is detected via APP_VERSION in
core/config.py on the branch (raw.githubusercontent — one small request);
the branch zip is fetched from codeload and extracted over the app folder
with the launcher's skip rules, so user state (data/config.json,
library.json, tracks.db, artists.txt, blacklist, cookies, downloads/) is
preserved. The restart goes through start.py (deps ensured) and the scan
runs right after boot via the data/scan_on_boot.flag marker.
"""
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REPO_OWNER = "KvaDRxniKuS"
REPO_NAME = "MuseNest"
DEFAULT_BRANCH = "main"
UA = "MuseNest-updater"

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Same rules as the launcher: user state survives the update.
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
SKIP_NAMES = {".git", "__pycache__", ".gitignore", ".venv", "venv"}


def log(msg):
    from . import status
    status.log.info(msg)


def _http_get(url, timeout=60):
    req = Request(url, headers={"User-Agent": UA,
                                "Accept": "application/vnd.github+json"})
    with urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_channel(text):
    val = "stable"
    for line in text.splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or s.startswith("#"):
            continue
        val = s.lower()
    if val in ("beta", "dev", "nightly"):
        return "beta"
    # «main»/«master» are explicit stable wishes, not typos — stable.
    return "stable"


def read_channel():
    # The data/ copy (next to config.json — where the user actually edits
    # settings) wins over a root copy: start.py used to auto-create a root
    # default «stable», which silently overrode a deliberate data/ «beta»
    # and pulled main (0.5.50) on every run.bat — a downgrade loop that
    # looked like «the update button does nothing».
    for path in (os.path.join(HERE, "data", "update_channel.txt"),
                 os.path.join(HERE, "update_channel.txt")):
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    return parse_channel(f.read())
            except OSError:
                break
    return "stable"


def parse_version(text):
    """APP_VERSION as an int tuple. Accepts both a raw config.py source and
    a bare version string («0.5.42»); None when neither matches."""
    m = re.search(r'APP_VERSION\s*=\s*"(\d+(?:\.\d+)*)"', str(text or ""))
    raw = m.group(1) if m else None
    if raw is None:
        s = str(text or "").strip()
        raw = s if re.fullmatch(r"\d+(?:\.\d+)*", s) else None
    if not raw:
        return None
    try:
        return tuple(int(p) for p in raw.split("."))
    except ValueError:
        return None


def current_version():
    from . import config as cfg_mod
    return cfg_mod.APP_VERSION


def remote_version(branch):
    """APP_VERSION of the branch tip; None on any network/parse failure."""
    url = (f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/"
           f"{branch}/core/config.py")
    try:
        return parse_version(_http_get(url, timeout=15).decode("utf-8",
                                                              "replace"))
    except (HTTPError, URLError, OSError):
        return None


def _commit_date(sha):
    """ISO committer date (naive UTC) of a commit; datetime.min on parse
    failure — mirrors start.py's proven by-date beta rule."""
    url = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/{sha}"
    data = json.loads(_http_get(url, timeout=15).decode("utf-8"))
    date_s = (
        ((data.get("commit") or {}).get("committer") or {}).get("date")
        or ((data.get("commit") or {}).get("author") or {}).get("date")
        or ""
    )
    try:
        return datetime.fromisoformat(
            date_s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return datetime.min


def newest_branch():
    """The branch whose last commit is the newest (the launcher's beta
    rule). A previous implementation picked «the first non-default branch
    from the alphabetical list» and let main overwrite the choice
    unconditionally — on beta the in-app updater therefore always resolved
    MAIN (0.5.50): the check said «актуальна» and the force button
    re-installed the old main zip while start.py (its own, correct
    by-date logic) kept pulling the real tip at boot. Same tie-break as
    start.py: on equal dates a non-default branch wins."""
    url = (f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}"
           f"/branches?per_page=100")
    items = json.loads(_http_get(url, timeout=20).decode("utf-8"))
    best, best_dt = DEFAULT_BRANCH, datetime.min
    for item in items:
        name = item.get("name") or ""
        if not name:
            continue
        sha = ((item.get("commit") or {}).get("sha")) or name
        try:
            dt = _commit_date(sha)
        except (HTTPError, URLError, OSError, json.JSONDecodeError):
            dt = datetime.min
        better = dt > best_dt
        if dt == best_dt and name != DEFAULT_BRANCH and best == DEFAULT_BRANCH:
            better = True
        if better:
            best_dt, best = dt, name
    return best


def resolve_branch():
    channel = read_channel()
    if channel == "beta":
        try:
            return newest_branch()
        except (HTTPError, URLError, OSError, json.JSONDecodeError):
            return DEFAULT_BRANCH
    return DEFAULT_BRANCH


def should_skip(rel):
    norm = rel.replace("\\", "/").lstrip("./")
    base = os.path.basename(norm)
    if base in SKIP_NAMES or base.endswith(".pyc"):
        return True
    return any(norm == p or norm.startswith(p) for p in SKIP_PREFIXES)


def apply_zip(blob):
    """Extract the branch zip over HERE, preserving user state. Returns the
    number of files written (changed or new)."""
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    if not names:
        raise RuntimeError("empty zip")
    root_prefix = names[0].split("/")[0] + "/"
    written = 0
    for info in zf.infolist():
        name = info.filename
        if not name.startswith(root_prefix):
            continue
        rel = name[len(root_prefix):]
        if not rel or rel.endswith("/"):
            continue
        if should_skip(rel):
            continue
        dest = os.path.join(HERE, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(zf.read(info))
        written += 1
    return written


def restart_now():
    """Restart the app so the NEW code actually runs.

    os.execv is NOT reliable here: under pythonw (a GUI-subsystem process
    on Windows) exec behaves as spawn-and-continue, so the OLD process
    stayed alive holding port 5000, the freshly spawned one died with
    «Address already in use» — the files were updated on disk but the old
    code kept running (the stuck 0.5.45 badge). Instead: remove the tray
    icon cleanly (no ghost left for a stray click), spawn a detached
    helper that waits for the port to free and re-launches start.py, then
    exit THIS process — the port is released and the new build binds."""
    try:
        from . import tray as tray_mod
        tray_mod.stop()
    except Exception:
        pass
    if os.name == "nt":
        _spawn_windows_restarter()
        os._exit(0)
    os.execv(_python(), [_python(), os.path.join(HERE, "start.py")])


def _spawn_windows_restarter():
    """A detached helper: wait for this process to release the port, then
    run start.py (which re-checks deps and starts the new app)."""
    import subprocess
    helper = (
        "import os, subprocess, sys, time\n"
        "time.sleep(3)\n"
        "os.chdir(%r)\n"
        "subprocess.Popen([sys.executable, 'start.py'], "
        "creationflags=0x08000000)\n"
    ) % (HERE,)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) \
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, "-c", helper], cwd=HERE,
                     creationflags=flags, close_fds=True)


def _python():
    return sys.executable


def mark_scan_on_boot():
    """The scan must happen right after the update restart."""
    data_dir = os.path.join(HERE, "data")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "scan_on_boot.flag"), "w",
              encoding="utf-8") as f:
        f.write("1")


def take_scan_on_boot_flag():
    """Consume the marker; True means «run the scan right after boot»."""
    path = os.path.join(HERE, "data", "scan_on_boot.flag")
    if not os.path.isfile(path):
        return False
    try:
        os.remove(path)
    except OSError:
        pass
    return True


def check_and_apply(cfg=None, do_restart=True, force=False):
    """One update check. Returns a short report dict; never raises.

    With ``force`` the version comparison is skipped: the branch zip is
    re-downloaded and applied even when the version matches — that also
    repairs a locally broken app tree. «updated» means the new code is
    already on disk — when ``do_restart`` is True the process has been
    replaced via execv (this line never returns in that case). Any network
    problem degrades to a no-op so the scheduled scan still runs."""
    from . import status
    report = {"ok": False, "action": "unknown", "message": ""}
    try:
        branch = resolve_branch()
    except Exception as e:
        report["message"] = f"Не удалось определить ветку: {e}"
        status.log.warning("Обновление: %s", report["message"])
        return report
    remote = remote_version(branch)
    if remote is None:
        report["action"] = "offline"
        report["message"] = "нет связи с GitHub — пропускаю проверку"
        status.log.info("Обновление: %s", report["message"])
        return report
    local = parse_version(current_version())
    if not force and local is not None and remote <= local:
        report["action"] = "up_to_date"
        report["ok"] = True
        report["message"] = f"актуальна ({current_version()})"
        return report

    new_v = ".".join(str(p) for p in remote)
    is_new = local is None or remote > local
    status.log.info("Обновление: %s версия %s (ветка %s, текущая %s) "
                    "— скачиваю", "найдена" if is_new else "переустановка",
                    new_v, branch, current_version())
    try:
        blob = _http_get(
            f"https://codeload.github.com/{REPO_OWNER}/{REPO_NAME}"
            f"/zip/refs/heads/{branch}", timeout=180)
        n = apply_zip(blob)
    except Exception as e:
        report["action"] = "error"
        report["message"] = f"загрузка не удалась: {e}"
        status.log.warning("Обновление: %s", report["message"])
        return report

    # A scheduled-restore scan is only needed when the version changed: a
    # forced re-apply of the same build does not re-download the library.
    if is_new:
        mark_scan_on_boot()
    status.log.info("Обновление до %s применено (%d файлов) — "
                    "перезапуск, состояние сохранено", new_v, n)
    report.update({"ok": True, "action": "updated", "version": new_v,
                   "files": n})
    if do_restart:
        restart_now()
    return report
