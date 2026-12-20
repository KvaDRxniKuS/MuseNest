"""Нативный загрузчик видео (0.5.75) — вкладка в духе Stacher.

Настоящий yt-dlp запускается как subprocess (python -m yt_dlp) — так
поддерживаются ВСЕ его аргументы без переизобретения парсера. Человекочитаемые
опции UI (режим, качество, плейлист, субтитры…) маппятся в argv; свободное
поле «дополнительные аргументы» проходит через shlex и добавляется последним
(им можно переопределить что угодно — это машина пользователя).

Прогресс читается из stdout через --progress-template (машинные строки
PROG|...), готовые файлы собираются из --print after_move:filepath.

Консольные окна: CREATE_NO_WINDOW на дочерние процессы (0.5.61). Прокси:
тот же YouTube-прокси из конфига (WARP socks5), что и у библиотечных
загрузок — отдельного проброса не нужно.
"""
import os
import re
import threading
import time
import shlex
import shutil
import subprocess
import sys
import collections

from . import config as cfg_mod
from . import status
from . import youtube as yt_mod

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# Machine-readable progress line: PROG|downloaded|total|percent|speed|eta
_PROG_TEMPLATE = (
    "download:PROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s"
    "|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s"
)

# Flags that exist only to feed this wrapper (hidden from the command preview).
_MACHINE_FLAGS = ("--newline", "--progress", "--progress-template",
                  "--print", "--no-simulate")

_QUALITY = {"best": "", "2160": "2160", "1440": "1440", "1080": "1080",
            "720": "720", "480": "480", "360": "360"}
_AUDIO_FORMATS = {"best": "", "mp3": "mp3", "m4a": "m4a", "opus": "opus",
                  "flac": "flac"}
_CONTAINERS = {"": "", "mp4": "mp4", "mkv": "mkv", "webm": "webm"}

_DEFAULT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"

_LOG_CAP = 400          # log lines kept per download
_FINISHED_KEEP = 20     # finished downloads kept in the registry


def normalize_url(url):
    """A http(s) URL or None — «нераспознанная ссылка отказывается»."""
    u = str(url or "").strip()
    if re.match(r"^https?://\S+$", u, re.IGNORECASE):
        return u
    return None


def _sanitize_part(name):
    """One folder-name part: no separators, no traversal, no reserved junk."""
    bad = '<>:"/\\|?*'
    out = []
    for ch in str(name or ""):
        if ch in bad or ch in "\x00\r\n":
            continue
        out.append(ch)
    name = "".join(out).strip().rstrip(".")
    return " ".join(name.split())


def output_folder(options, cfg):
    """The -P folder: save_folder by default; a RELATIVE option value is a
    sanitized subfolder of save_folder; an absolute path passes as-is (the
    user's machine, their choice — like Stacher's target directory)."""
    base = cfg.get("save_folder") or os.path.join(os.getcwd(), "downloads")
    raw = str((options or {}).get("folder") or "").strip()
    if raw and os.path.isabs(raw):
        return os.path.normpath(raw)
    parts = [p for p in (_sanitize_part(x) for x in raw.replace("\\", "/").split("/"))
             if p and p not in (".", "..")]
    return os.path.normpath(os.path.join(base, *parts))


def build_args(options, cfg=None):
    """Human-readable options → yt-dlp argv (the REAL command, all of it).

    Unknown option keys are ignored; values outside the known sets fall back
    to their defaults — the UI sends exactly these keys, and extra_args is
    the escape hatch for everything else."""
    cfg = cfg or {}
    o = options or {}
    argv = []

    mode = o.get("mode") if o.get("mode") in ("video", "audio", "video_only") \
        else "video"
    height = _QUALITY.get(o.get("quality"), "")
    container = _CONTAINERS.get(o.get("container") or "", "")

    # ---- format selection -------------------------------------------------
    if mode == "audio":
        argv += ["-x"]
        fmt = _AUDIO_FORMATS.get(o.get("audio_format") or "mp3", "mp3")
        if fmt:
            argv += ["--audio-format", fmt]
    elif mode == "video_only":
        argv += ["-f", "bv*" + (f"[height<={height}]" if height else "")]
    else:  # video
        if height:
            argv += ["-f", f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"]
        else:
            argv += ["-f", "bv*+ba/b"]
        if container:
            argv += ["--merge-output-format", container]

    # ---- playlist handling ------------------------------------------------
    pl = o.get("playlist") or "single"
    m = re.match(r"^(first|last):(\d{1,4})$", str(pl))
    if pl == "full":
        argv += ["--yes-playlist"]
    elif m:
        n = int(m.group(2))
        # yt-dlp item spec: «1:5» = первые 5, «-5:-1» = последние 5
        item = "-%d:-1" % n if m.group(1) == "last" else "1:%d" % n
        argv += ["--yes-playlist", "--playlist-items", item]
    else:
        # «single» и всё неизвестное — только это видео (без догадок)
        argv += ["--no-playlist"]

    # ---- trim (in/out), 0.5.77 ----------------------------------------------
    if o.get("trim"):
        ok_a, a = _parse_timestamp(o.get("trim_start"))
        ok_b, b = _parse_timestamp(o.get("trim_end"))
        if not ok_a or not ok_b:
            raise ValueError("Границы фрагмента: секунды или Ч:ММ:СС "
                             "(напр. 90 или 0:01:30)")
        if a is not None or b is not None:
            lo = _fmt_secs(a) if a is not None else "0"
            hi = _fmt_secs(b) if b is not None else "inf"
            if a is not None and b is not None and b <= a:
                raise ValueError("Конец фрагмента должен быть позже начала")
            argv += ["--download-sections", f"*{lo}-{hi}"]
            if o.get("trim_keyframes"):
                argv += ["--force-keyframes-at-cuts"]

    # ---- metadata / covers / subs ------------------------------------------
    if o.get("embed_metadata"):
        argv += ["--embed-metadata"]
    if o.get("embed_thumbnail"):
        argv += ["--embed-thumbnail"]
    if o.get("embed_subs"):
        langs = str(o.get("subs_lang") or "").strip() or "ru,en"
        argv += ["--embed-subs", "--sub-langs", langs]
        if o.get("subs_auto"):
            argv += ["--write-auto-subs"]

    # ---- network limits -----------------------------------------------------
    rate = str(o.get("rate_limit") or "").strip()
    if re.match(r"^\d+(\.\d+)?[KkMmGg]?$", rate):
        argv += ["--limit-rate", rate]
    try:
        frags = int(o.get("concurrent_fragments") or 1)
    except (TypeError, ValueError):
        frags = 1
    if frags > 1:
        argv += ["--concurrent-fragments", str(min(frags, 16))]

    browser = str(o.get("cookies_browser") or "").strip().lower()
    if browser and browser != "none":
        argv += ["--cookies-from-browser", browser]

    # ---- where the files land ------------------------------------------------
    folder = output_folder(o, cfg)
    argv += ["-P", folder]
    template = str(o.get("filename_template") or "").strip() or _DEFAULT_TEMPLATE
    argv += ["-o", template]

    # ---- proxy: the same YouTube proxy the library downloads use -------------
    proxy = yt_mod._yt_proxy_url(cfg)
    if proxy:
        argv += ["--proxy", proxy]

    # ---- user's extra args LAST (they may override anything above) -----------
    extra = str(o.get("extra_args") or "").strip()
    if extra:
        try:
            argv += shlex.split(extra)
        except ValueError as e:
            raise ValueError("Не разобрать дополнительные аргументы: %s" % e)

    return argv


def _parse_timestamp(v):
    """User in/out bound -> (ok, seconds | None). Empty = (True, None) —
    an open edge; garbage = (False, None) — refused, never guessed.
    Accepts 90, 1:30, 0:01:30."""
    s = str(v or "").strip()
    if not s:
        return True, None
    if not re.match(r"^\d{1,3}(:\d{1,2}){0,2}$", s):
        return False, None
    parts = [int(p) for p in s.split(":")]
    secs = 0
    for p in parts:
        secs = secs * 60 + p
    return True, secs


def _fmt_secs(v):
    return str(int(v)) if float(v).is_integer() else ("%.1f" % v)


_INFO_CACHE = {}
_INFO_TTL = 600.0
_INFO_LOCK = threading.Lock()


def fetch_info(url, cfg=None):
    """Video metadata for the preview card (0.5.77): title, channel,
    duration, thumbnail — one flat-ish extraction, cached per URL for
    10 minutes so typing does not refetch. Raises ValueError (bad url)
    or RuntimeError (extraction failed) — both carry human messages."""
    u = normalize_url(url)
    if not u:
        raise ValueError("Некорректная ссылка — нужен http(s) URL")
    now = time.time()
    with _INFO_LOCK:
        hit = _INFO_CACHE.get(u)
        if hit and now - hit[0] < _INFO_TTL:
            return hit[1]
    import yt_dlp
    opts = dict(yt_mod._base_opts(cfg))
    opts.update({"quiet": True, "no_warnings": True, "noplaylist": True,
                 "skip_download": True})
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(u, download=False)
    except Exception as e:
        msg = " ".join(str(e).split())[:180]
        raise RuntimeError("Не получить данные видео: %s" % msg)
    if not info:
        raise RuntimeError("Видео не найдено (или сайт не поддерживается)")
    out = {
        "title": str(info.get("title") or "")[:200],
        "channel": str(info.get("channel") or info.get("uploader") or "")[:120],
        "duration": int(info.get("duration") or 0),
        "thumbnail": str(info.get("thumbnail") or ""),
        "webpage_url": str(info.get("webpage_url") or u),
        "view_count": info.get("view_count"),
        "upload_date": str(info.get("upload_date") or ""),
    }
    with _INFO_LOCK:
        _INFO_CACHE[u] = (time.time(), out)
    return out


def machine_args(url, options, cfg=None):
    """Full argv for the subprocess: the user's command + wrapper plumbing
    (progress template, title + final-file print, newline output)."""
    return build_args(options, cfg) + [
        "--newline", "--progress", "--progress-template", _PROG_TEMPLATE,
        "--print", "after_move:title", "--print", "after_move:filepath",
        "--no-simulate", url,
    ]


def command_preview(url, options, cfg=None):
    """The human-visible command: everything except the wrapper plumbing —
    «все аргументы в человекочитаемом виде», копируемое в терминал."""
    argv = build_args(options, cfg) + [normalize_url(url) or str(url or "")]
    return "yt-dlp " + " ".join(shlex.quote(a) for a in argv)


# ---------------------------------------------------------------------------
# Registry + runner
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_downloads = {}          # job_id -> state dict
_counter = 0


def _new_job_id():
    global _counter
    with _lock:
        _counter += 1
        return "nd%d" % _counter


def _prune_finished():
    # caller holds _lock
    done = [k for k, v in _downloads.items()
            if v["state"] in ("done", "error", "cancelled")]
    done.sort(key=lambda k: _downloads[k]["finished"] or 0)
    while len(done) > _FINISHED_KEEP:
        _downloads.pop(done.pop(0), None)


def get_state(job_id):
    with _lock:
        st = _downloads.get(job_id)
        if not st:
            return None
        out = {k: st[k] for k in ("id", "state", "percent", "speed", "eta",
                                  "stage", "url", "command", "code", "error",
                                  "folder", "title")}
        out["files"] = list(st["files"])
        out["log"] = list(st["log"])[-120:]
        return out


def cancel(job_id):
    with _lock:
        st = _downloads.get(job_id)
        if not st or st["state"] != "running":
            return False
        st["cancel_requested"] = True
        proc = st.get("proc")
    if proc is not None and proc.poll() is None:
        if os.name == "nt":
            # yt-dlp spawns ffmpeg children — kill the whole tree
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, timeout=10)
            except Exception:
                proc.kill()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    return True


_PROG_RE = re.compile(r"^PROG\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)$")
_STAGE_RE = re.compile(r"^\[(info|download|ExtractAudio|EmbedThumbnail|"
                       r"EmbedSubtitle|Merger|Metadata|MoveFiles)\]")


def _feed_line(st, line):
    """One stdout line → progress / stage / file / log."""
    line = line.rstrip("\r\n")
    if not line:
        return
    m = _PROG_RE.match(line)
    if m:
        try:
            pct = float(str(m.group(3)).strip().rstrip("%"))
            st["percent"] = max(0.0, min(100.0, pct))
        except ValueError:
            pass
        st["speed"] = str(m.group(4)).strip() or st.get("speed")
        st["eta"] = str(m.group(5)).strip() or st.get("eta")
        st["stage"] = "⬇️ Скачивание"
        return
    p = line.strip()
    if os.path.isabs(p) and os.path.exists(p):
        if p not in st["files"]:
            st["files"].append(p)
            st["stage"] = "📄 %s" % os.path.basename(p)
            status.log.info("Нативная загрузка: готов файл %s", p)
        return
    # «after_move:title» prints the bare title (no brackets, not a path) —
    # never swallow ERROR/WARNING lines
    if not line.startswith("[") and not line.startswith(("ERROR", "WARNING")) \
            and st["title"] == "":
        st["title"] = p[:120]
        return
    if line.startswith("[info] Downloading video ") or \
            line.startswith("[download] Downloading item"):
        st["stage"] = "📋 Плейлист: %s" % line.split(" ", 3)[-1][:40]
        st["percent"] = 0.0
    elif line.startswith(("[ExtractAudio]", "[EmbedThumbnail]",
                          "[EmbedSubtitle]", "[Merger]", "[Metadata]",
                          "[MoveFiles]")):
        st["stage"] = "🔧 Обработка: %s" % line[1:].split("]", 1)[0]
    elif line.startswith("[download] Destination:"):
        st["stage"] = "⬇️ Скачивание"
        st["percent"] = 0.0
    st["log"].append(line)


def _run_download(job_id, url, options):
    st = _downloads[job_id]
    cfg = cfg_mod.load_config()
    argv = machine_args(url, options, cfg)
    st["folder"] = output_folder(options, cfg)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        st["log"].append("$ yt-dlp " + " ".join(shlex.quote(a) for a in argv))
        proc = subprocess.Popen(
            [sys.executable, "-m", "yt_dlp"] + argv,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            env=env, creationflags=flags)
        st["proc"] = proc
    except Exception as e:
        st["state"] = "error"
        st["error"] = "Не запустить yt-dlp: %s" % e
        st["finished"] = time.time()
        return

    for line in proc.stdout:
        if st["cancel_requested"]:
            break
        _feed_line(st, line)
    code = proc.wait()
    st["code"] = code
    if st["cancel_requested"]:
        st["state"] = "cancelled"
        st["error"] = "Остановлено пользователем"
    elif code == 0:
        st["state"] = "done"
        st["percent"] = 100.0
        st["stage"] = "✅ Готово"
        if st["files"]:
            status.log.info("Нативная загрузка завершена: %d файл(ов) в %s",
                            len(st["files"]), st["folder"])
        else:
            st["error"] = "yt-dlp не вернул путь к файлу — см. лог"
    else:
        st["state"] = "error"
        st["error"] = "yt-dlp завершился с кодом %d" % code
        tail = [l for l in st["log"] if l.startswith("ERROR") or
                "ERROR:" in l][-3:]
        if tail:
            st["error"] += ": " + " | ".join(t.split("ERROR:", 1)[-1].strip()
                                             for t in tail)
    st["finished"] = time.time()
    st["proc"] = None
    with _lock:
        _prune_finished()


def start_download(url, options):
    """Validate + register + spawn. Returns (job_id, command) or raises
    ValueError with a human message."""
    u = normalize_url(url)
    if not u:
        raise ValueError("Некорректная ссылка — нужен http(s) URL")
    if shutil.which("ffmpeg") is None and (options or {}).get("mode") == "audio":
        status.log.warning("ffmpeg не найден — конвертация аудио не сработает")
    cfg = cfg_mod.load_config()
    argv = build_args(options, cfg)
    command = "yt-dlp " + " ".join(shlex.quote(a) for a in argv + [u])
    job_id = _new_job_id()
    with _lock:
        _downloads[job_id] = {
            "id": job_id, "state": "running", "percent": 0.0,
            "speed": "", "eta": "", "stage": "🚀 Запуск yt-dlp",
            "url": u, "command": command, "code": None, "error": None,
            "folder": output_folder(options, cfg), "title": "",
            "files": [], "log": collections.deque(maxlen=_LOG_CAP),
            "cancel_requested": False, "proc": None, "finished": None,
        }
    threading.Thread(target=_run_download, args=(job_id, u, options or {}),
                     daemon=True, name="native-dl-%s" % job_id).start()
    return job_id, command
