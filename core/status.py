import logging
import collections
import threading
import datetime

logger = logging.getLogger("tracker")
logger.setLevel(logging.INFO)
logger.propagate = False

# 0.5.82: 1000 lines was too small for a big scan — the box "forgot" its
# own beginning; 5000 keeps a full scan plus some slack. Combined with
# prefill_log_tail() (tracker.log tail on boot) the UI keeps history
# across restarts instead of starting from a blank box.
_log_buffer = collections.deque(maxlen=5000)
_lock = threading.Lock()
_counter_lock = threading.Lock()

# The artist whose tracks THIS thread is currently processing (0.5.82):
# scan_artist / process_track / _force_one set it, the buffer handler
# stamps every record — the UI groups the log by artist. Thread-local on
# purpose: parallel workers log interleaved and must not steal each
# other's artist.
_artist_ctx = threading.local()


def set_log_artist(name):
    _artist_ctx.name = str(name or "")


def get_log_artist():
    return getattr(_artist_ctx, "name", "") or ""


class BufferHandler(logging.Handler):
    def emit(self, record):
        with _lock:
            _log_buffer.append({
                "ts": datetime.datetime.now().strftime("%d.%m %H:%M:%S"),
                "level": record.levelname,
                "message": record.getMessage(),
                "artist": get_log_artist(),
            })


if not any(isinstance(h, BufferHandler) for h in logger.handlers):
    logger.addHandler(BufferHandler())

log = logger

status = {
    "running": False,
    "stop_requested": False,
    "current_artist": "",
    "current_stage": "Ожидание",
    "threads_info": {},
    "processed": 0,
    "found": 0,
    "downloaded": 0,
    "skipped": 0,
    "failed": 0,
    "last_scan": None,
    "next_scan": None,
    "ffmpeg": False,
}


def get_logs():
    with _lock:
        return list(_log_buffer)


_RE_FILE_LOG = __import__("re").compile(
    r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})[^ ]*\s+(\w+)\s(.*)$")
# Scan markers let the history replay carry the artist tag (0.5.84):
# everything between «=== Scanning artist: A ===» and the next marker
# (or a scan summary) belongs to A — the per-track worker lines of that
# window are all A's tracks. Resolution lines carry the artist in the
# message and are tagged directly.
_RE_SCAN_MARKER = __import__("re").compile(
    r"=== Scanning artist: (.+?) ===")
_RE_RESOLVED = __import__("re").compile(
    r"Resolved artist by (?:ID|name): (.+?) \(")
_RE_SCAN_BORDER = __import__("re").compile(
    r"^(Scan finished\.|Начинаю сканирование|⏹ Запрошена принудительная остановка)")


def prefill_log_tail(path, max_lines=400):
    """Seed the UI log buffer with the tail of tracker.log (0.5.82).

    «Логи перестали вестись по истории»: the in-memory buffer died with
    the process, so every restart (auto-update, tray) opened with a
    blank log box. The file handler always kept the full history — this
    feeds its last lines back into the buffer at boot. Prefilled lines
    carry no artist tag (thread context is gone), so they render as
    plain history without group headers. Best-effort: a missing or
    unreadable file is not an error.
    """
    try:
        import os
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            # Tail read: tracker.log grows for years, no full-file scan.
            f.seek(max(0, size - 512 * 1024))
            chunk = f.read().decode("utf-8", errors="replace")
        lines = chunk.splitlines()
        if max(0, size - 512 * 1024) > 0:
            lines = lines[1:]  # drop the cut-off first line
        parsed = []
        cur = ""
        for ln in lines[-max_lines:]:
            m = _RE_FILE_LOG.match(ln)
            if not m:
                continue
            _y, mo, _d, hh, mm, ss, lvl, msg = m.groups()
            artist = ""
            mk = _RE_SCAN_MARKER.search(msg)
            if mk:
                cur = mk.group(1)          # a new artist block starts
                artist = cur
            elif _RE_SCAN_BORDER.match(msg):
                cur = ""                   # the scan (or its stop) ended
            else:
                rv = _RE_RESOLVED.search(msg)
                if rv:
                    artist = rv.group(1)   # resolution line of the block
                else:
                    artist = cur
            parsed.append({
                "ts": "%s.%s %s:%s:%s" % (mo, _d, hh, mm, ss),
                "level": lvl,
                "message": msg,
                "artist": artist,
            })
        with _lock:
            _log_buffer.extend(parsed)
        return len(parsed)
    except Exception:
        return 0


def inc(key, n=1):
    with _counter_lock:
        status[key] = status.get(key, 0) + n


def set_thread_state(worker_id, state, task):
    """Set worker state/task. Always resets download progress."""
    with _counter_lock:
        status["threads_info"][str(worker_id)] = {
            "state": state,
            "task": task,
            "progress": None,
        }


def set_thread_progress(worker_id, progress):
    """Update download progress for a worker without touching state/task."""
    with _counter_lock:
        info = status["threads_info"].setdefault(
            str(worker_id), {"state": "downloading", "task": "", "progress": None}
        )
        info["progress"] = progress


def reset_counters():
    with _counter_lock:
        for k in ("processed", "found", "downloaded", "skipped", "failed"):
            status[k] = 0
        status["current_artist"] = ""
        status["current_stage"] = "Ожидание"
        status["threads_info"] = {}
        status["stop_requested"] = False

