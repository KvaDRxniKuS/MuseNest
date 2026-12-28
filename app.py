import os
import sys
import threading
import datetime
import logging
import time
import json
import uuid
import re
import shutil
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import config as cfg_mod
from core import spotify as sp_mod
from core import source as src_mod
from core import status, db, monitor, library as lib_mod
from core import jobs as jobs_mod
from core import updater as updater_mod
from core import youtube as yt_mod
from core import native_dl
from core import ffmpeg_bin
from core import winproc as _winproc
from flask import Flask, render_template, request, jsonify

# The very first thing: netstat/taskkill/pip/ffmpeg — ours and yt-dlp's —
# must never flash a console window under pythonw (0.5.61).
_winproc.suppress_console_windows()

app = Flask(__name__)

BASE_DIR = cfg_mod.BASE_DIR

# How long /api/artist_search waits for its four source workers before it
# answers with whatever arrived. Individual requests carry their own 5-8s
# timeouts; this is the ceiling for the whole search.
SEARCH_BUDGET_S = 6


def _short_err(err):
    """One-line reason for a failed source, for messages shown to the user."""
    text = str(err) or err.__class__.__name__
    text = " ".join(text.split())
    return text if len(text) <= 160 else text[:157] + "..."


log = status.logger
_fh = logging.FileHandler(os.path.join(BASE_DIR, "tracker.log"), encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(_fh)

# Silence Werkzeug HTTP request logs in console
logging.getLogger("werkzeug").setLevel(logging.ERROR)

_RE_SCAN_FINISHED = re.compile(r"Scan finished\. Downloaded: (\d+), Failed: (\d+)")
_RE_SCAN_STOPPED = re.compile(r"⏹ Запрошена принудительная остановка")
_RE_LOG_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})")


def _restore_last_state(log_path=None, cfg=None):
    """0.5.71 (restored): after an app restart the status line and the
    worker badges went BLANK until the next scan — the auto-update restart
    (a release landing mid-day) left the UI looking dead for hours.

    Restores the LAST known pre-restart state:
      * worker badges (threads_info) — the slot count from the config's
        download_threads, marked «✅ Готово» (what a finished scan leaves);
      * downloaded/failed counters + last_scan — from the last
        «Scan finished. Downloaded: N, Failed: M» line in tracker.log;
      * the stage line — «✅ Завершено (до рестарта)» / «⏹ Остановлено
        (до рестарта)», so it's obvious this is history, not a live scan.
    Pure log/config restore: nothing here claims a scan is running, and a
    running scan (post-update boot scan) is never touched.
    """
    if status.status["running"]:
        return
    try:
        if cfg is None:
            cfg = cfg_mod.load_config()
        workers = max(1, int(cfg.get("download_threads", 4) or 4))
    except Exception:
        workers = 4
    for w in range(1, workers + 1):
        status.status["threads_info"][str(w)] = {
            "state": "idle", "task": "✅ Готово", "progress": None}

    path = log_path or os.path.join(BASE_DIR, "tracker.log")
    finished = None        # (downloaded, failed, iso_ts)
    stopped_after = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _RE_SCAN_FINISHED.search(line)
                if m:
                    ts = _RE_LOG_TS.match(line)
                    finished = (int(m.group(1)), int(m.group(2)),
                                "%sT%s" % (ts.group(1), ts.group(2)) if ts
                                else None)
                    stopped_after = False
                    continue
                if _RE_SCAN_STOPPED.search(line):
                    stopped_after = True
    except OSError:
        return
    if finished is None:
        return
    status.status["downloaded"] = finished[0]
    status.status["failed"] = finished[1]
    if finished[2]:
        status.status["last_scan"] = finished[2]
    status.status["current_stage"] = (
        "⏹ Остановлено (до рестарта)" if stopped_after
        else "✅ Завершено (до рестарта)")
    status.log.info("Восстановлено состояние до рестарта: скачано %d, "
                    "ошибок %d (последний скан %s)",
                    finished[0], finished[1], finished[2] or "—")


# 0.5.82: the UI log box keeps its history across restarts — the tail of
# tracker.log (the file handler always wrote it) seeds the buffer.
try:
    _hist = status.prefill_log_tail(os.path.join(BASE_DIR, "tracker.log"))
    if _hist:
        log.info("Загружено %d строк истории из tracker.log", _hist)
except Exception:
    log.exception("Log history prefill failed")

db.init()
_ff_resolved = ffmpeg_bin.resolve_ffmpeg(cfg_mod.load_config())
status.status["ffmpeg"] = _ff_resolved is not None
if _ff_resolved:
    log.info("ffmpeg: %s", _ff_resolved)
else:
    log.warning(ffmpeg_bin.missing_message())
jobs_mod.start()

# 0.5.71: bring the status line + worker badges back after a restart —
# they used to go blank until the next scan.
try:
    _restore_last_state()
except Exception:
    log.exception("Post-restart state restore failed")

# The updater thread is started further down (after _update_loop is
# defined): a direct reference here raised NameError at startup and the
# update thread silently never ran (0.5.70).

log.info("MuseNest v%s запущен", cfg_mod.APP_VERSION)


def _scheduler():
    while True:
        try:
            c = cfg_mod.load_config()
            interval = max(1, int(c.get("monitor_interval_minutes", 60))) * 60
        except Exception as e:
            interval = 600
        
        status.status["next_scan"] = (
            datetime.datetime.now() + datetime.timedelta(seconds=interval)
        ).isoformat()
        
        # Sleep first so the server startup doesn't trigger an immediate background scan.
        # Background scans will only run after the scheduled interval has passed.
        # Manual scans can still be triggered immediately via the UI button.
        time.sleep(interval)
        
        try:
            c = cfg_mod.load_config()
            if c["monitor_enabled"] and c.get("artists") and c.get("spotify_client_id"):
                monitor.run_scan(c)
        except Exception as e:
            log.error("Scheduler error: %s", e)


def _update_loop():
    """Update checks are NOT tied to monitoring being enabled.

    The check rides the same interval as the re-scan («сперва обновление,
    потом скан») but runs in its own thread: monitoring off, a config
    hiccup or an absent Spotify id must never block updates. The first
    check comes ~1 minute after boot — a tray-hidden app picks up a new
    release without waiting for the first scheduled scan. When a new
    version is applied, the process is replaced (state preserved) and the
    scan runs right after boot via the scan_on_boot flag."""
    time.sleep(60)   # let the boot settle
    while True:
        try:
            c = cfg_mod.load_config()
            interval_min = max(1, int(c.get("monitor_interval_minutes", 60)))
        except Exception:
            interval_min = 60
        try:
            updater_mod.check_and_apply(c)
        except Exception as e:
            log.error("Update check failed: %s", e)
        time.sleep(interval_min * 60)


# The updater thread: periodic version checks (independent of monitoring)
# with an automatic restart when a new release lands. Started HERE, after
# the def above — at the top of the file the name didn't exist yet, and
# the startup raised NameError, so auto-update never ticked (0.5.70).
try:
    threading.Thread(target=_update_loop, daemon=True).start()
except Exception as e:
    log.error("Failed to start the update loop: %s", e)


def _scan_on_boot():
    """The scheduled scan that follows an update restart."""
    try:
        time.sleep(5)
        c = cfg_mod.load_config()
        if c["monitor_enabled"] and c.get("artists") and c.get("spotify_client_id"):
            status.log.info("Запуск скана после обновления")
            monitor.run_scan(c)
    except Exception as e:
        log.error("Post-update scan failed: %s", e)


# An update restart must not swallow the scheduled scan: the updater leaves
# a marker and the scan starts right after boot.
try:
    if updater_mod.take_scan_on_boot_flag():
        threading.Thread(target=_scan_on_boot, daemon=True).start()
except Exception as e:
    log.error("scan_on_boot check failed: %s", e)


@app.route("/")
def index():
    # The version is baked into the HTML by the SERVER: a stale cached
    # app.js can never hide which build is actually running.
    return render_template("index.html", app_version=cfg_mod.APP_VERSION)


@app.route("/api/settings", methods=["GET"])
def get_settings():
    c = cfg_mod.load_config()
    c["app_version"] = cfg_mod.APP_VERSION
    return jsonify(c)


@app.route("/api/settings", methods=["POST"])
def post_settings():
    data = request.get_json(force=True, silent=True) or {}
    c = cfg_mod.load_config()
    for k, v in data.items():
        if k == "app_version":
            continue
        c[k] = v
    c = cfg_mod.sanitize_config(c)
    cfg_mod.save_config(c)
    c["app_version"] = cfg_mod.APP_VERSION
    return jsonify(c)


@app.route("/api/artist/move", methods=["POST"])
def artist_move():
    """Physically relocate the artist's folder when the UI category changes
    (drag&drop or the genre dropdown)."""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "message": "No artist name"}), 400
    c = cfg_mod.load_config()
    try:
        res = lib_mod.move_artist_files(
            c, name,
            old_genre=data.get("old_genre") or "",
            new_genre=data.get("new_genre") or "",
        )
        return jsonify({"ok": True, **res})
    except Exception as e:
        log.exception("Artist move failed")
        return jsonify({"ok": False, "message": str(e)}), 500


@app.route("/api/folder/move", methods=["POST"])
def folder_move():
    """Physically relocate a whole category folder (folder drag&drop)."""
    data = request.get_json(force=True, silent=True) or {}
    old_path = (data.get("old_path") or "").strip()
    new_path = (data.get("new_path") or "").strip()
    if not old_path or not new_path:
        return jsonify({"ok": False, "message": "No folder path"}), 400
    c = cfg_mod.load_config()
    try:
        res = lib_mod.move_genre_folder(c, old_path, new_path)
        return jsonify({"ok": True, **res})
    except Exception as e:
        log.exception("Folder move failed")
        return jsonify({"ok": False, "message": str(e)}), 500


@app.route("/api/pick_folder", methods=["POST"])
def pick_folder():
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="Выберите папку для сохранения треков")
        root.destroy()
        if folder:
            return jsonify({"ok": True, "path": os.path.abspath(folder)})
        return jsonify({"ok": False, "canceled": True})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 500


# Force update from the UI: state shared between the POST that starts the
# check and the GET the button polls while the worker runs.
_update_state = {"running": False, "result": None}
_update_lock = threading.Lock()


@app.route("/api/update/check", methods=["POST"])
def update_check():
    """Start an immediate update check (force = re-apply even when the
    version matches). The heavy work runs in a thread: when an update is
    applied the process is REPLACED via execv and this connection dies —
    the UI notices and waits for the server to come back."""
    with _update_lock:
        if _update_state["running"]:
            return jsonify({"ok": False,
                            "message": "Update check already running"}), 409
        _update_state["running"] = True
        _update_state["result"] = None
    data = request.get_json(force=True, silent=True) or {}
    force = bool(data.get("force"))

    def _work():
        try:
            c = cfg_mod.load_config()
            res = updater_mod.check_and_apply(c, do_restart=True,
                                              force=force)
        except Exception as e:
            res = {"ok": False, "action": "error", "message": str(e)}
        with _update_lock:
            _update_state["running"] = False
            _update_state["result"] = res

    threading.Thread(target=_work, daemon=True).start()
    return jsonify({"ok": True, "started": True})


@app.route("/api/update/state", methods=["GET"])
def update_state():
    with _update_lock:
        return jsonify({"ok": True, **_update_state})


@app.route("/api/youtube/channel_from_video", methods=["POST"])
def youtube_channel_from_video():
    """Resolve ANY pasted YouTube link to the artist's CHANNEL URL.

    Channel links are normalized in place; a video link (watch / youtu.be /
    shorts) is resolved via one flat metadata fetch. The UI calls this while
    adding an artist so the search zone (youtube_channels) can be set at
    add-time."""
    import re as _re
    from core import youtube as yt_mod
    data = request.get_json(force=True, silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "message": "No url"}), 400
    ch = yt_mod.normalize_channel_input(url)
    if ch:
        return jsonify({"ok": True, "channel": ch})
    m = _re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", url)
    if not m:
        return jsonify({"ok": False,
                        "message": "Не похоже на ссылку YouTube "
                                   "(канал или видео)"}), 400
    channel = yt_mod.fetch_video_channel(m.group(1), cfg_mod.load_config())
    if not channel:
        return jsonify({"ok": False,
                        "message": "Не удалось определить канал видео"}), 502
    return jsonify({"ok": True, "channel": channel})


def _spawn_scan_thread(c):
    """Start the scan in a daemon thread — shared by /api/scan and the
    post-«Сверить файлы» resume (0.5.72)."""
    threading.Thread(target=monitor.run_scan, args=(c,), daemon=True).start()


def _wait_scan_stopped(timeout_s=180.0):
    """Wait until the running scan actually stops (its workers finish the
    in-flight downloads). «Сверить файлы» moves/deletes files — that file
    surgery must not race a live download. Bounded: a stuck «running» flag
    must not stall the check forever."""
    deadline = time.time() + timeout_s
    while status.status["running"] and time.time() < deadline:
        time.sleep(0.2)


@app.route("/api/scan", methods=["POST"])
def scan():
    c = cfg_mod.load_config()
    if status.status["running"]:
        return jsonify({"ok": False, "message": "Scan already running"}), 409
    _spawn_scan_thread(c)
    return jsonify({"ok": True})


@app.route("/api/stop", methods=["POST"])
def stop_scan():
    status.status["stop_requested"] = True
    status.log.info("⏹ Запрошена принудительная остановка сканирования...")
    return jsonify({"ok": True})


@app.route("/api/status", methods=["GET"])
def get_status():
    try:
        channel = updater_mod.read_channel()
    except Exception:
        channel = "stable"
    try:
        totals = lib_mod.library_totals_cached()
    except Exception:
        totals = {}
    payload = {
        "status": status.status,
        "logs": status.get_logs(),
        "jobs": jobs_mod.list_jobs(include_result=False),
        "app_version": cfg_mod.APP_VERSION,
        "update_channel": channel,
        "totals": totals,
    }
    return jsonify(payload)


@app.route("/api/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    job = jobs_mod.get_job(job_id)
    if not job:
        return jsonify({"ok": False, "message": "Job not found"}), 404
    return jsonify({"ok": True, "job": job})


@app.route("/api/tracks", methods=["GET"])
def get_tracks():
    return jsonify(db.get_all_tracks())


@app.route("/api/test_spotify", methods=["POST"])
def test_spotify():
    c = cfg_mod.load_config()
    try:
        proxy = (c.get("proxy") or "").strip() or None
        sp = sp_mod.SpotifyClient(c["spotify_client_id"], c["spotify_client_secret"], proxy=proxy)
        sp._auth()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/artist_search", methods=["POST"])
def artist_search():
    """Search artists in the configured source, or resolve a pasted ID/URL.
    Safely searches both platforms without throwing a 403, and fetches both Spotify ID
    and Deezer ID for each result, so the user can select whether to monitor by Spotify or Deezer."""
    data = request.get_json(force=True, silent=True) or {}
    q = (data.get("query") or "").strip()
    if not q:
        return jsonify([])
    try:
        c = cfg_mod.load_config()
        kind, val = src_mod.parse_input(q)
        
        proxy = (c.get("proxy") or "").strip() or None
        ds = src_mod.DeezerSource(proxy=proxy)
        mb = src_mod.MusicBrainzSource(proxy=proxy)
        sp = None
        cid = (c.get("spotify_client_id") or "").strip()
        csec = (c.get("spotify_client_secret") or "").strip()
        if cid and csec:
            try:
                sp = sp_mod.SpotifyClient(cid, csec, proxy=proxy)
            except Exception as e:
                log.warning("Spotify client init failed during search: %s", e)
                sp = None

        results = []
        
        if kind == "spotify_id":
            spotify_id = val
            name = None
            followers = 0
            link = f"https://open.spotify.com/artist/{val}"
            
            if sp:
                try:
                    sa = sp.get_artist(val)
                    name = sa.get("name")
                    followers = sa.get("followers", 0)
                    link = sa.get("link", link)
                except Exception as e:
                    log.warning("Spotify get_artist failed for ID %s: %s", val, e)
            
            from core import catalog as cat_mod
            if not cat_mod.is_real_artist_name(name, val):
                try:
                    name = src_mod.resolve_spotify_name(val)
                except Exception as e:
                    log.warning("Spotify name resolve failed for ID %s: %s", val, e)
                    name = name if cat_mod.is_real_artist_name(name, val) else None
            if not cat_mod.is_real_artist_name(name, val):
                try:
                    from core import yandex as ya_mod
                    # last resort: cannot search YM by spotify id
                    name = cat_mod.resolve_public_artist_name(val) or name
                except Exception:
                    pass
            if not cat_mod.is_real_artist_name(name, val):
                name = val
            
            deezer_id = None
            if name:
                try:
                    da_list = ds.search_artists(name, limit=1)
                    if da_list:
                        deezer_id = da_list[0]["id"]
                except Exception as e:
                    log.warning("Deezer search failed during Spotify ID resolve: %s", e)
                    
            results.append({
                "id": spotify_id,
                "name": name,
                "spotify_id": spotify_id,
                "deezer_id": deezer_id,
                "followers": followers,
                "link": link,
                "spotify_name": name
            })
            
        elif kind == "deezer_id":
            deezer_id = val
            name = None
            followers = 0
            try:
                da = ds.get_artist(val)
                name = da.get("name")
                followers = da.get("followers", 0)
            except Exception as e:
                log.warning("Deezer get_artist failed for ID %s: %s", val, e)
                name = val
                
            spotify_id = None
            link = f"https://www.deezer.com/artist/{val}"
            
            if sp and name:
                try:
                    sa_list = sp.search_artists(name, limit=1)
                    if sa_list:
                        spotify_id = sa_list[0]["id"]
                        followers = sa_list[0].get("followers", 0)
                        link = sa_list[0].get("link", link)
                except Exception as e:
                    log.warning("Spotify search failed during Deezer ID resolve: %s", e)
                    
            results.append({
                "id": deezer_id,
                "name": name,
                "spotify_id": spotify_id,
                "deezer_id": deezer_id,
                "followers": followers,
                "link": link,
                "spotify_name": name if spotify_id else None
            })
            
        else:
            from concurrent.futures import (ThreadPoolExecutor, as_completed,
                                            TimeoutError as FuturesTimeout)
            from core import yandex as ya_mod

            def _dz():
                return [("deezer", x) for x in (ds.search_artists(q, limit=8) or [])]

            def _ya():
                ya = ya_mod.YandexSource(token=(c.get("yandex_token") or "").strip() or None)
                return [("yandex", x) for x in (ya.search_artists(q, limit=8) or [])]

            def _sp():
                if not sp:
                    return []
                return [("spotify", x) for x in (sp.search_artists(q, limit=8) or [])]

            def _zv():
                from core import zvuk as zv_mod
                zv = zv_mod.ZvukSource(token=(c.get("zvuk_token") or "").strip() or None, proxy=proxy)
                return [("zvuk", x) for x in (zv.search_artists(q, limit=8) or [])]

            buckets = {"spotify": [], "yandex": [], "deezer": [], "zvuk": []}
            errors = {}
            # Not a `with` block on purpose: leaving one calls shutdown(wait=True),
            # which sat here until every hung request hit its own socket timeout.
            # That is what made the timeout below pure decoration - a single dead
            # source held the whole search open for as long as it liked.
            ex = ThreadPoolExecutor(max_workers=4)
            try:
                futs = {ex.submit(_dz): "deezer", ex.submit(_ya): "yandex",
                        ex.submit(_sp): "spotify", ex.submit(_zv): "zvuk"}
                try:
                    for fut in as_completed(futs, timeout=SEARCH_BUDGET_S):
                        src_name = futs[fut]
                        try:
                            for kind_hit, item in fut.result() or []:
                                buckets[kind_hit].append(item)
                        except Exception as e:
                            errors[src_name] = _short_err(e)
                            log.warning("Search worker failed for %s (%s): %s", q, src_name, e)
                except FuturesTimeout:
                    for fut, src_name in futs.items():
                        if not fut.done():
                            errors[src_name] = f"нет ответа за {SEARCH_BUDGET_S} с"
                            log.warning("Search worker timed out for %s: %s", q, src_name)
            finally:
                ex.shutdown(wait=False)

            seen = {}
            def _add(item, via, sid=None, did=None, yid=None, zvid=None):
                nm = (item.get("name") or "").strip()
                if not nm:
                    return
                key = "".join(ch for ch in nm.casefold() if ch.isalnum())
                if not key:
                    return
                if key in seen:
                    row = seen[key]
                    if sid and not row.get("spotify_id"):
                        row["spotify_id"] = sid
                        row["spotify_name"] = nm
                        row["link"] = item.get("link") or f"https://open.spotify.com/artist/{sid}"
                    if did and not row.get("deezer_id"):
                        row["deezer_id"] = did
                    if yid and not row.get("yandex_id"):
                        row["yandex_id"] = yid
                    if zvid and not row.get("zvuk_id"):
                        row["zvuk_id"] = zvid
                    if item.get("followers") and (item.get("followers") or 0) > (row.get("followers") or 0):
                        row["followers"] = item.get("followers") or 0
                    if via in ("yandex", "zvuk") and not row.get("via"):
                        row["via"] = via
                    return
                row = {
                    "id": sid or yid or did or zvid or item.get("id"),
                    "name": nm,
                    "spotify_id": sid,
                    "deezer_id": did,
                    "yandex_id": yid,
                    "zvuk_id": zvid,
                    "followers": item.get("followers", 0) or 0,
                    "link": item.get("link") or (
                        f"https://open.spotify.com/artist/{sid}" if sid
                        else (f"https://music.yandex.ru/artist/{str(yid).replace('ya-', '')}" if yid
                              else (f"https://zvuk.com/artist/{zvid}" if zvid
                                    else (f"https://www.deezer.com/artist/{did}" if did else None)))
                    ),
                    "spotify_name": nm if sid else None,
                    "via": via,
                }
                seen[key] = row
                results.append(row)

            for sa in buckets["spotify"]:
                _add(sa, "spotify", sid=sa.get("id"))
            for ya_a in buckets["yandex"]:
                _add(ya_a, "yandex", yid=ya_a.get("id"))
            for zv_a in buckets["zvuk"]:
                _add(zv_a, "zvuk", zvid=zv_a.get("id"))
            for da in buckets["deezer"]:
                _add(da, "deezer", did=da.get("id"))

            if not results and errors:
                # An empty list here is indistinguishable from "no such artist"
                # in the UI, so say what actually happened.
                detail = "; ".join(f"{name}: {why}" for name, why in sorted(errors.items()))
                log.warning("Artist search for %r found nothing, all sources failed: %s", q, detail)
                return jsonify({
                    "error": "Поиск не удался — ни один источник не ответил. " + detail,
                    "sources": errors,
                }), 502

        return jsonify(results)
    except Exception as e:
        log.exception("Error in artist_search")
        return jsonify({"error": str(e)}), 500


@app.route("/api/library", methods=["GET"])
def get_library():
    resp = jsonify(lib_mod.attach_source_urls(lib_mod.load_library()))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


def _background_metadata_update(only_name=None):
    """Return a zero-arg callable that resolves one artist (or the whole
    library) and persists results. Runs inside the background job worker."""
    def _run():
        # Runs immediately, even during a scan: the write phase of
        # update_library_metadata re-reads the library and merges under the
        # locks, so it cannot clobber the scan's syncs. Waiting here was a
        # trap — a stuck "running" flag (a crashed scan) stalled every added
        # artist for an hour.
        c = cfg_mod.load_config()
        lib_mod.update_library_metadata(c, only_name=only_name)
    return _run


def _background_files_check(resume_scan=False):
    """Zero-arg callable that re-checks files on disk and auto-sorts folders.
    Returns the repair+verification REPORT (0.5.69) — job.result carries it,
    the UI shows it when «Сверить файлы» finishes.

    ``resume_scan`` (0.5.72): the endpoint stops a running scan before the
    check; when the scan WAS running, it is restarted here, after the file
    surgery is done.
    """
    def _run():
        c = cfg_mod.load_config()
        # First: bring every artist's physical folder in line with the config
        # (self-heal missed category moves, merge re-download duplicates).
        try:
            lib_mod.reconcile_artists_files(c)
        except Exception:
            status.log.exception("Artist folder reconciliation failed")
        # Then the full repair pass: same-named track dedup in the tree and
        # same-named file dedup on disk (full album wins, newest fallback),
        # DB rows re-pointed at the kept files — plus the VERIFIER with its
        # replacement report (per-reason counters, 0.5.65/0.5.69).
        stats = {}
        try:
            stats = lib_mod.repair_library_files(c) or {}
        except Exception:
            status.log.exception("Library repair failed")
        lib_mod.check_library_files(c)
        if stats:
            status.log.info(
                "Отчёт «Сверить файлы»: замен верификатором %d "
                "(%s), помечено ранее %d, проверено %d; дубли треков %d, "
                "файлов %d, строк БД %d, стоп-лист удалено %d",
                stats.get("metadata_deleted", 0),
                # a zero-replacement check (the common case) used to crash
                # the report with «not enough arguments for format string»
                ", ".join("%s: %d" % (k, v) for k, v in
                          sorted((stats.get("verified_by_code") or {}).items()))
                or "—",
                stats.get("already_stamped", 0),
                stats.get("verified_ok", 0),
                stats.get("tracks_deduped", 0),
                stats.get("files_deduped", 0),
                stats.get("db_updated", 0),
                stats.get("blacklist_deleted", 0))
        if resume_scan and not status.status["running"]:
            # 0.5.72: the scan that was stopped for the check comes back.
            status.log.info("🔁 Возобновляю скан после «Сверить файлы»")
            _spawn_scan_thread(cfg_mod.load_config())
        return stats
    return _run


@app.route("/api/library/update", methods=["POST"])
def update_library():
    data = request.get_json(force=True, silent=True) or {}
    only = (data.get("artist") or request.args.get("artist") or "").strip() or None
    # No 409 while a scan runs: resolve jobs are safe to run concurrently
    # (their write phase re-reads and merges under the locks).
    job_id = jobs_mod.submit(
        "resolve", only or "", _background_metadata_update(only_name=only)
    )
    return jsonify({"ok": True, "background": True, "job_id": job_id})


@app.route("/api/library/check", methods=["POST"])
def check_library():
    # 0.5.72: no more 409 «Scan already running». «Сверить файлы» moves and
    # deletes files, so a running scan is STOPPED first (its workers finish
    # the in-flight downloads) — and when a scan WAS running before the
    # check, it restarts automatically once the check is done.
    was_running = bool(status.status["running"])
    if was_running:
        status.status["stop_requested"] = True
        status.log.info(
            "⏹ Скан приостановлен для «Сверить файлы» — "
            "возобновится после сверки")
        _wait_scan_stopped()
    job_id = jobs_mod.submit(
        "files", "", _background_files_check(resume_scan=was_running))
    return jsonify({"ok": True, "background": True, "job_id": job_id})


# ---------------------------------------------------------------------------
# «Открыть папку артиста / файл» в проводнике (0.5.73)
# ---------------------------------------------------------------------------

_IS_WINDOWS = os.name == "nt"


def _inside_save(path, cfg):
    """The client never names a path (only ids/names), but the resolved
    path still must be inside the library root before any OS open."""
    base = os.path.realpath(cfg.get("save_folder") or "")
    if not base:
        return False
    real = os.path.realpath(path)
    return real == base or real.lower().startswith(base.lower() + os.sep)


def _os_open_folder(path):
    """Open a FOLDER in the OS file manager (Explorer on Windows)."""
    if _IS_WINDOWS:
        startfile = getattr(os, "startfile", None)
        if startfile:
            startfile(path)
            return
    subprocess.Popen(["xdg-open", path],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _os_reveal_file(path):
    """Reveal a FILE in the file manager: on Windows — Explorer with the
    file SELECTED (/select); elsewhere — open the containing folder."""
    if _IS_WINDOWS:
        # explorer returns exit code 1 even on success — never checked.
        subprocess.Popen(
            ["explorer", "/select,", os.path.normpath(path)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
    subprocess.Popen(["xdg-open", os.path.dirname(path) or path],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@app.route("/api/open_folder", methods=["POST"])
def open_artist_folder():
    """«Открыть папку артиста» (0.5.73): resolve the artist's physical
    folder from the CONFIG rules (the same ones the downloader builds by —
    save_folder + genre categories + sanitized name) and open it in the
    file manager. The client sends the artist NAME only, never a path."""
    data = request.get_json(force=True, silent=True) or {}
    artist = (data.get("artist") or "").strip()
    if not artist:
        return jsonify({"ok": False, "message": "No artist provided"}), 400
    c = cfg_mod.load_config()
    folder = monitor.artist_folder_path(c, artist)
    if not os.path.isdir(folder):
        return jsonify({"ok": False,
                        "message": "Папка артиста не найдена: %s" % folder}), 404
    if not _inside_save(folder, c):
        return jsonify({"ok": False, "message": "Путь вне библиотеки"}), 400
    _os_open_folder(folder)
    return jsonify({"ok": True, "path": folder})


@app.route("/api/open_track", methods=["POST"])
def open_track_file():
    """«Открыть файл трека» (0.5.73): find the track's actual file by its
    id in the DB (newest row, the same one is_downloaded trusts) and reveal
    it in the file manager. The client sends the track id, never a path."""
    data = request.get_json(force=True, silent=True) or {}
    track_id = str(data.get("track_id") or "")
    if not track_id:
        return jsonify({"ok": False, "message": "No track provided"}), 400
    row = db.get_row_by_spotify_id(track_id) or {}
    path = row.get("filepath") or ""
    if not path or not os.path.isfile(path):
        return jsonify({"ok": False,
                        "message": "Файл трека не найден на диске"}), 404
    c = cfg_mod.load_config()
    if not _inside_save(path, c):
        return jsonify({"ok": False, "message": "Путь вне библиотеки"}), 400
    _os_reveal_file(path)
    return jsonify({"ok": True, "path": path})


@app.route("/api/track/pin_source", methods=["POST"])
def pin_track_source():
    """⚓ Свой источник для трека (0.5.79): «в общем артист загружается на
    звуке, а конкретный трек хочется с ютуба» — track_id + ссылка
    YouTube/Zvuk (normalized at save, no guessing). Empty url clears the
    pin back to the automatic flow."""
    data = request.get_json(force=True, silent=True) or {}
    track_id = str(data.get("track_id") or "").strip()
    if not track_id:
        return jsonify({"ok": False, "message": "No track provided"}), 400
    url = str(data.get("url") or "").strip()
    c = cfg_mod.load_config()
    manual = dict(c.get("manual_tracks") or {})
    if not url:
        if track_id in manual:
            manual.pop(track_id)
            c["manual_tracks"] = manual
            cfg_mod.save_config(c)
            status.log.info("⚓ Трек %s: закрепление снято (автоматика)",
                            track_id)
        return jsonify({"ok": True, "pinned": None})
    parsed = yt_mod.normalize_manual_track_url(url)
    if not parsed:
        return jsonify({"ok": False,
                        "message": "Не распознал ссылку — нужна "
                                   "YouTube или Zvuk"}), 400
    kind, vid = parsed
    manual[track_id] = {"source": kind, "id": vid}
    c["manual_tracks"] = manual
    cfg_mod.save_config(c)
    status.log.info("⚓ Трек %s закреплён за %s: %s", track_id, kind, vid)
    return jsonify({"ok": True, "pinned": {"source": kind, "id": vid}})


# ---------------------------------------------------------------------------
# Нативный загрузчик видео (0.5.75) — вкладка в духе Stacher
# ---------------------------------------------------------------------------

@app.route("/api/native/preview", methods=["POST"])
def native_preview():
    """Equivalent yt-dlp command for the current human-readable options —
    «все аргументы в человекочитаемом виде», live preview before the run."""
    data = request.get_json(force=True, silent=True) or {}
    url = native_dl.normalize_url(data.get("url"))
    if not url:
        return jsonify({"ok": False, "command": ""})
    try:
        command = native_dl.command_preview(url, data, cfg_mod.load_config())
    except ValueError as e:
        return jsonify({"ok": False, "command": "", "message": str(e)})
    return jsonify({"ok": True, "command": command})


@app.route("/api/native/download", methods=["POST"])
def native_download():
    """Start a native yt-dlp download in its own thread (NOT the bg-job
    queue — a long video must not block library resolve jobs)."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        job_id, command = native_dl.start_download(data.get("url"), data)
    except ValueError as e:
        return jsonify({"ok": False, "message": str(e)}), 400
    return jsonify({"ok": True, "job_id": job_id, "command": command})


@app.route("/api/native/info", methods=["POST"])
def native_info():
    """Preview-card metadata for the pasted link (0.5.77): title, channel,
    duration, thumbnail. Extraction failures come back as a 502 with a
    human message — the card just shows them inline."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        info = native_dl.fetch_info(data.get("url"), cfg_mod.load_config())
    except ValueError as e:
        return jsonify({"ok": False, "message": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"ok": False, "message": str(e)}), 502
    return jsonify(dict(ok=True, **info))


@app.route("/api/native/state", methods=["GET"])
def native_state():
    job_id = request.args.get("job_id") or ""
    st = native_dl.get_state(job_id)
    if not st:
        return jsonify({"ok": False, "message": "No such download"}), 404
    return jsonify({"ok": True, **st})


@app.route("/api/native/cancel", methods=["POST"])
def native_cancel():
    data = request.get_json(force=True, silent=True) or {}
    if not native_dl.cancel(data.get("job_id") or ""):
        return jsonify({"ok": False, "message": "Загрузка не активна"}), 404
    return jsonify({"ok": True})


@app.route("/api/native/open_result", methods=["POST"])
def native_open_result():
    """Open the finished download's target folder in the file manager —
    the path comes from OUR registry (server-side), never from the client."""
    data = request.get_json(force=True, silent=True) or {}
    st = native_dl.get_state(data.get("job_id") or "")
    if not st or not st.get("folder"):
        return jsonify({"ok": False, "message": "Загрузка не найдена"}), 404
    folder = st["folder"]
    if not os.path.isdir(folder):
        return jsonify({"ok": False, "message": "Папка не найдена"}), 404
    _os_open_folder(folder)
    return jsonify({"ok": True, "path": folder})


# ---------------------------------------------------------------------------
# Downloader self-check with live progress (progress bar in the UI)
# ---------------------------------------------------------------------------
_dl_checks = {}
_dl_check_lock = threading.Lock()
_dl_check_running = {"run_id": None}


@app.route("/api/downloader/check/start", methods=["POST"])
def downloader_check_start():
    """Start the downloader self-test in the background and return immediately.

    The old ``/api/youtube/check`` blocked the HTTP request for up to 45 s with
    no feedback; this returns a run_id and the UI polls for stage/percent.
    """
    from core import youtube as yt_mod
    data = request.get_json(force=True, silent=True) or {}
    try:
        timeout = max(10, min(180, int(data.get("timeout") or 45)))
    except (TypeError, ValueError):
        timeout = 45

    with _dl_check_lock:
        existing = _dl_check_running.get("run_id")
        if existing and _dl_checks.get(existing, {}).get("status") == "running":
            return jsonify({"ok": True, "run_id": existing, "already_running": True})
        run_id = uuid.uuid4().hex[:12]
        _dl_checks[run_id] = {
            "run_id": run_id,
            "status": "running",
            "stage_key": "prepare",
            "stage": "Подготовка",
            "percent": 0,
            "message": "",
            "result": None,
            "error": None,
            "started_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
            "elapsed_s": 0.0,
            "timeout": timeout,
        }
        _dl_check_running["run_id"] = run_id
        # keep memory bounded
        if len(_dl_checks) > 10:
            for old in sorted(_dl_checks, key=lambda k: _dl_checks[k]["started_at"])[:len(_dl_checks) - 10]:
                _dl_checks.pop(old, None)

    cfg = cfg_mod.load_config()
    started = time.time()

    def _on_progress(p):
        with _dl_check_lock:
            st = _dl_checks.get(run_id)
            if not st:
                return
            st["stage_key"] = p.get("stage_key") or st["stage_key"]
            st["stage"] = p.get("stage") or st["stage"]
            if p.get("percent") is not None:
                st["percent"] = round(float(p["percent"]), 1)
            st["message"] = p.get("message") or ""
            st["elapsed_s"] = round(time.time() - started, 1)

    def _worker():
        try:
            res = yt_mod.downloader_check(cfg, timeout=timeout, on_progress=_on_progress)
            err = None
        except Exception as e:
            log.exception("Downloader check failed")
            res = {"ok": False, "test": {"ok": False, "message": str(e), "detail": ""}}
            err = str(e)
        with _dl_check_lock:
            st = _dl_checks.get(run_id)
            if st:
                st["status"] = "done"
                st["result"] = res
                st["error"] = err
                st["percent"] = 100
                st["finished_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st["elapsed_s"] = round(time.time() - started, 1)
                ok = bool(res and res.get("ok") and (res.get("test") or {}).get("ok"))
                st["stage_key"] = "done" if ok else "failed"
                st["stage"] = "Готово" if ok else "Проверка не пройдена"
                st["message"] = ((res.get("test") or {}).get("message") or "") if res else ""

    threading.Thread(target=_worker, daemon=True, name="downloader-check-%s" % run_id).start()
    return jsonify({"ok": True, "run_id": run_id, "timeout": timeout})


@app.route("/api/downloader/check/state/<run_id>", methods=["GET"])
def downloader_check_state(run_id):
    with _dl_check_lock:
        st = _dl_checks.get(run_id)
        if not st:
            return jsonify({"ok": False, "message": "Проверка не найдена"}), 404
        return jsonify({"ok": True, "state": dict(st)})


@app.route("/api/youtube/check", methods=["POST"])
def youtube_check():
    """Live self-test of the download pipeline (yt-dlp + ffmpeg)."""
    from core import youtube as yt_mod
    c = cfg_mod.load_config()
    try:
        res = yt_mod.downloader_check(c)
        # Pin the working proxy scheme so downloads reuse it without re-testing
        # (MASQUE/WARP: socks5h vs plain socks5 is decided empirically here).
        used = res.get("proxy_used")
        if res.get("ok") and (c.get("youtube_proxy") or "").strip() and used:
            scheme = yt_mod._proxy_scheme_of(used)
            if scheme and (c.get("youtube_proxy_scheme") or "auto") != scheme:
                c2 = cfg_mod.load_config()
                c2["youtube_proxy_scheme"] = scheme
                cfg_mod.save_config(c2)
        return jsonify({"ok": res.get("ok"), "result": res})
    except Exception as e:
        log.exception("YouTube check failed")
        return jsonify({"ok": False, "result": {"ok": False, "message": str(e)}}), 500


@app.route("/api/manual_download", methods=["POST"])
def manual_download():
    """Ручная загрузка одного трека по ссылке (0.5.67): «как просто
    скачивалка». YouTube watch/shorts/live/youtu.be или Zvuk track-страница
    (+ голый zvuk-идентификатор). Работает по тем же трубам, что и
    библиотечные загрузки (pacing, прокси, теги с обложкой для Zvuk),
    в фоновом job'е с прогресс-логом. Нераспознанная ссылка не качается
    — она НЕ угадывается."""
    data = request.get_json(force=True, silent=True) or {}
    raw_url = str(data.get("url") or "").strip()
    artist_name = str(data.get("artist") or "").strip()
    track_name = str(data.get("name") or "").strip()
    parsed = yt_mod.normalize_manual_track_url(raw_url)
    if not parsed:
        return jsonify({"ok": False, "message":
                        "Не распознал ссылку — ожидается YouTube "
                        "(watch/shorts/youtu.be) или Zvuk (zvuk.com/track/N)"}), 400
    kind, track_id = parsed

    def _runner():
        return [monitor.manual_download(kind, track_id, artist_name,
                                        track_name, cfg_mod.load_config())]

    job_id = jobs_mod.submit("download", track_name or raw_url, _runner)
    return jsonify({"ok": True, "background": True, "job_id": job_id,
                    "kind": kind, "track_id": track_id})


@app.route("/api/force_download", methods=["POST"])
def force_download():
    """Force-download a single track / whole album / whole artist, ignoring
    the skipped/no-match flags. Runs in a background job and reports the real
    per-track result (so the yt-dlp exit-code-1 error is surfaced to the user).

    Allowed DURING a running scan (0.5.70): downloads from both paths share
    the pacing router and every tree/DB write is under _LIB_LOCK, so a
    force job cannot corrupt anything — the old «Scan already running» 409
    just blocked the button for the whole (minutes-long) auto-scan window."""
    data = request.get_json(force=True, silent=True) or {}
    artist_id = data.get("artist_id") or data.get("artist") or None
    album_id = data.get("album_id") or None
    track_id = data.get("track_id") or None
    if not artist_id and not album_id and not track_id:
        return jsonify({"ok": False, "message": "No target provided"}), 400

    c = cfg_mod.load_config()
    tasks = lib_mod.collect_download_tasks(artist_id=artist_id, album_id=album_id, track_id=track_id)
    if not tasks:
        return jsonify({"ok": True, "background": False, "job_id": None,
                        "results": [], "message": "No pending tracks to force-download"})

    def _runner():
        return monitor.force_download_tracks(tasks, c)

    job_id = jobs_mod.submit("download", (data.get("name") or ""), _runner)
    return jsonify({"ok": True, "background": True, "job_id": job_id, "count": len(tasks)})


@app.route("/api/library/import_local", methods=["POST"])
def import_local_folders():
    try:
        c = cfg_mod.load_config()
        save_folder = c.get("save_folder", "downloads")
        if not os.path.exists(save_folder):
            return jsonify({"ok": False, "message": f"Save folder not found: {save_folder}"}), 400
            
        existing_artist_names = {str(a.get("name") or "").lower().strip() for a in c.get("artists", [])}
        
        # Scan for all leaf directories containing mp3 files or loose "Artist - Track.mp3" files
        leaf_dirs = [] # list of parts
        loose_artist_candidates = [] # list of tuples: (artist_name, genre_path)
        
        for root, dirs, files in os.walk(save_folder):
            mp3s = [f for f in files if f.lower().endswith(".mp3")]
            if mp3s:
                rel = os.path.relpath(root, save_folder)
                parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
                
                # Check for loose files with format "Artist - Track.mp3"
                has_loose_files = False
                for f in mp3s:
                    if " - " in f:
                        artist_part = f.split(" - ", 1)[0].strip()
                        if artist_part and len(artist_part) > 1:
                            gpath = "/".join(parts) if parts else ""
                            loose_artist_candidates.append((artist_part, gpath))
                            has_loose_files = True
                            
                # If no loose "Artist - Track" files found, treat directories as artist/album hierarchy
                if not has_loose_files and parts:
                    leaf_dirs.append(parts)
                    
        # Merge all tasks
        tasks = []
        for p in leaf_dirs:
            if p not in tasks:
                tasks.append(p)
        for cand in loose_artist_candidates:
            if cand not in tasks:
                tasks.append(cand)
                
        if not tasks:
            return jsonify({"ok": True, "added": 0, "message": "No music files (.mp3) found on disk."})
            
        # We will resolve candidates in a thread pool
        from concurrent.futures import ThreadPoolExecutor, as_completed
        ds = src_mod.DeezerSource()
        new_artists_to_append = []
        seen_resolved = set()
        
        def resolve_artist_task(item):
            # Case 1: Loose artist name and genre path candidate
            if isinstance(item, tuple):
                name, gpath = item
                try:
                    da_list = ds.search_artists(name, limit=1)
                    if da_list:
                        official_name = da_list[0]["name"]
                        return {
                            "id": da_list[0]["id"],
                            "name": official_name,
                            "source": "deezer",
                            "spotify_name": None,
                            "spotify_id": None,
                            "deezer_id": da_list[0]["id"],
                            "genre_path": gpath
                        }
                except Exception:
                    pass
                return {
                    "id": None,
                    "name": name,
                    "source": "deezer",
                    "spotify_name": None,
                    "spotify_id": None,
                    "deezer_id": None,
                    "genre_path": gpath
                }
                
            # Case 2: Folder path parts list
            parts = item
            # Candidate A: standard "Artist/Album" folder hierarchy
            if len(parts) >= 2:
                cand_a = parts[-2]
                gpath_a = "/".join(parts[:-2])
                try:
                    da_list = ds.search_artists(cand_a, limit=1)
                    if da_list:
                        official_name = da_list[0]["name"]
                        if official_name.lower().strip() == cand_a.lower().strip() or cand_a.lower().strip() in official_name.lower():
                            return {
                                "id": da_list[0]["id"],
                                "name": official_name,
                                "source": "deezer",
                                "spotify_name": None,
                                "spotify_id": None,
                                "deezer_id": da_list[0]["id"],
                                "genre_path": gpath_a
                            }
                except Exception:
                    pass
            
            # Candidate B: tracks are saved directly in "Artist" folder (no album folder)
            cand_b = parts[-1]
            gpath_b = "/".join(parts[:-1])
            try:
                da_list = ds.search_artists(cand_b, limit=1)
                if da_list:
                    official_name = da_list[0]["name"]
                    if official_name.lower().strip() == cand_b.lower().strip() or cand_b.lower().strip() in official_name.lower():
                        return {
                            "id": da_list[0]["id"],
                            "name": official_name,
                            "source": "deezer",
                            "spotify_name": None,
                            "spotify_id": None,
                            "deezer_id": da_list[0]["id"],
                            "genre_path": gpath_b
                        }
            except Exception:
                pass
            
            # Fallback if search didn't find any clean match
            if len(parts) >= 2:
                return {
                    "id": None,
                    "name": parts[-2],
                    "source": "deezer",
                    "spotify_name": None,
                    "spotify_id": None,
                    "deezer_id": None,
                    "genre_path": "/".join(parts[:-2])
                }
            else:
                return {
                    "id": None,
                    "name": parts[-1],
                    "source": "deezer",
                    "spotify_name": None,
                    "spotify_id": None,
                    "deezer_id": None,
                    "genre_path": ""
                }

        # Resolve all candidates in parallel
        added_count = 0
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {executor.submit(resolve_artist_task, t): t for t in tasks}
            for fut in as_completed(futures):
                try:
                    res = fut.result()
                    if res:
                        key = res["name"].lower().strip()
                        if key and key not in existing_artist_names and key not in seen_resolved:
                            seen_resolved.add(key)
                            new_artists_to_append.append(res)
                            added_count += 1
                except Exception:
                    pass
                    
        if added_count > 0:
            c["artists"].extend(new_artists_to_append)
            c = cfg_mod.sanitize_config(c)
            cfg_mod.save_config(c)
            
            # Sync metadata of new artists into library
            lib = lib_mod.update_library_metadata(c)
        else:
            lib = lib_mod.load_library()
            
        return jsonify({"ok": True, "added": added_count, "library": lib})
        
    except Exception as e:
        log.exception("Failed to import local folders")
        return jsonify({"ok": False, "message": str(e)}), 500


@app.route("/api/library/toggle_ignore", methods=["POST"])
def toggle_library_ignore():
    data = request.get_json(force=True, silent=True) or {}
    artist_id = data.get("artist_id")
    album_id = data.get("album_id")
    track_id = data.get("track_id")
    if not artist_id:
        return jsonify({"ok": False, "message": "Missing artist_id"}), 400
    try:
        lib = lib_mod.toggle_ignore(artist_id, album_id, track_id)
        return jsonify({"ok": True, "library": lib})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 500


@app.route("/api/library/reset_filter_errors", methods=["POST"])
def reset_filter_errors():
    try:
        lib = lib_mod.reset_filter_errors()
        return jsonify({"ok": True, "library": lib})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 500

@app.route("/api/quit", methods=["POST"])
def quit_app():
    """Localhost-only stop handle: lets a fresh instance (or the user's
    tooling) shut down a running MuseNest whose tray icon is gone."""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"ok": False, "message": "localhost only"}), 403
    log.info("Получен запрос на остановку MuseNest (localhost)")
    try:
        status.status["stop_requested"] = True
    except Exception:
        pass

    def _die():
        os._exit(0)

    threading.Timer(0.3, _die).start()
    return jsonify({"ok": True})


@app.route("/api/translations", methods=["GET"])
def list_translations():
    folder = os.path.join(BASE_DIR, "data", "translations")
    os.makedirs(folder, exist_ok=True)
    files = [f[:-4] for f in os.listdir(folder) if f.endswith(".txt")]
    return jsonify(sorted(files))


@app.route("/api/translations/<lang>", methods=["GET"])
def get_translation(lang):
    # Sanitize lang string to prevent traversal
    lang = "".join(c for c in lang if c.isalnum() or c in "-_")
    path = os.path.join(BASE_DIR, "data", "translations", f"{lang}.txt")
    if not os.path.exists(path):
        return jsonify({"error": "Translation file not found"}), 404
        
    translations = {}
    with open(path, "r", encoding="utf-8") as f:
        current_key = None
        current_val = []
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if ":" in line and not line.startswith(" "):
                # Save previous
                if current_key:
                    translations[current_key] = "\n".join(current_val).replace("\\n", "\n")
                parts = line.split(":", 1)
                current_key = parts[0].strip()
                current_val = [parts[1].strip()]
            else:
                if current_key:
                    current_val.append(line.rstrip("\r\n"))
        # Save last
        if current_key:
            translations[current_key] = "\n".join(current_val).replace("\\n", "\n")
            
    return jsonify(translations)


def _probe_is_musenest(port, timeout=2):
    """Does the thing holding the port answer like MuseNest?
    True / False (answers, but not ours) / None (nothing answers — a hung
    listener)."""
    import json as _json
    from urllib.request import urlopen as _urlopen
    try:
        with _urlopen("http://127.0.0.1:%d/api/settings" % port,
                      timeout=timeout) as r:
            data = _json.loads(r.read().decode("utf-8", "replace"))
        return isinstance(data, dict) and "app_version" in data
    except Exception:
        return None


def _busy_pid(port):
    """The PID listening on the port (Windows netstat; None otherwise)."""
    if os.name != "nt":
        return None
    import subprocess as _sp
    try:
        out = _sp.run(["netstat", "-ano"], capture_output=True, text=True,
                      timeout=10).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":%d" % port) \
                and parts[3].upper() == "LISTENING":
            return parts[4]
    return None


def _heal_busy_port(port):
    """A stuck instance (the pre-0.5.50 restart chain could leave one)
    holds the port: identify it — MuseNest answers /api/settings, or
    NOTHING answers (a hung listener) — and stop it, so run.bat always
    wins. A foreign app that ANSWERS is left alone."""
    pid = _busy_pid(port)
    if not pid:
        return False
    ours = _probe_is_musenest(port)
    if ours is False:
        log.warning("Порт %s занят чужим приложением (pid %s) — не трогаю",
                    port, pid)
        return False
    import subprocess as _sp
    try:
        _sp.run(["taskkill", "/F", "/PID", pid], capture_output=True,
                timeout=10)
        log.warning("Порт %s был занят зависшим экземпляром MuseNest "
                    "(pid %s) — остановлен", port, pid)
        return True
    except Exception as e:
        log.warning("Не удалось остановить зависший экземпляр (pid %s): %s",
                    pid, e)
        return False


def _port_free(port, attempts=10):
    """True when the port can be bound right now (retry ~10 s: an update
    restart releases it within a second, TIME_WAIT edges settle)."""
    import socket as _socket
    for _ in range(max(1, attempts)):
        probe = _socket.socket()
        try:
            probe.bind(("0.0.0.0", port))
            return True
        except OSError:
            time.sleep(1)
        finally:
            try:
                probe.close()
            except OSError:
                pass
    return False


if __name__ == "__main__":
    threading.Thread(target=_scheduler, daemon=True).start()

    def _tag_backfill():
        # «Прогон по всем существующим»: bring already-downloaded files up to
        # par (artist in ID3 metadata) once the server is up.
        time.sleep(2.0)
        try:
            from core import tags as tags_mod
            tags_mod.backfill_tags()
        except Exception as e:
            log.warning("Startup tag backfill failed: %s", e)

    threading.Thread(target=_tag_backfill, daemon=True).start()
    port = int(os.environ.get("PORT", 5000))

    # Bind BEFORE the tray icon is created: a doomed second instance (e.g.
    # spawned by an update restart racing the old process) must not leave
    # an extra tray icon behind. A STUCK instance (a pre-0.5.50 restart
    # could leave one holding the port) is stopped first — run.bat wins.
    if os.name == "nt" and not _port_free(port, attempts=1):
        _heal_busy_port(port)
    if not _port_free(port):
        log.warning("Порт %s занят — MuseNest уже запущен; выхожу", port)
        sys.exit(0)

    # No auto-open of the site: the tray icon's left click (or «Открыть
    # MuseNest») is what summons the dispatcher, on demand.

    # Windows: the app lives in the system tray — the dispatcher page does
    # not have to stay open. Without pystray/Pillow (or on headless hosts)
    # the old console behaviour simply continues.
    if os.name == "nt":
        try:
            from core import tray as tray_mod

            def _exit_app():
                log.info("Shutting down MuseNest from the tray…")
                threading.Timer(0.5, lambda: os._exit(0)).start()

            if tray_mod.start(port, on_exit=_exit_app):
                log.info("MuseNest свёрнут в трей — откройте иконку, чтобы "
                         "вернуть интерфейс")
        except Exception as e:
            log.warning("Tray mode failed (%s) — console mode", e)

    log.info("Starting server on http://127.0.0.1:%s/", port)
    try:
        # Bind to 0.0.0.0 so the host preview proxy can reach the app.
        app.run(host="0.0.0.0", port=port, threaded=True)
    except (KeyboardInterrupt, SystemExit):
        print("\n[✔] Сервер успешно остановлен.")
        sys.exit(0)

