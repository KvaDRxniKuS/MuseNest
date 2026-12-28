import os
import time
import socket
import datetime
import random
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, wait as cf_wait

from . import config as cfg_mod
from . import source as src_mod
from . import youtube as yt_mod
from . import matcher as mat_mod
from . import db as db_mod
from . import status
from . import downloader as dl_mod
from . import tags as tags_mod
from . import covers as covers_mod
from . import qualifiers
from . import config as _cfg_base

# Set global socket timeout so yt-dlp requests don't hang forever
socket.setdefaulttimeout(35)


def _sanitize(name):
    bad = '<>:\"/\\|?*'
    out = []
    for ch in str(name):
        if ch in bad:
            continue
        out.append(ch)
    name = "".join(out).strip().rstrip(".")
    name = " ".join(name.split())
    return name[:180] or "untitled"


def _stopped():
    return status.status.get("stop_requested", False)


def set_thread_state(worker_id, state, task):
    status.set_thread_state(worker_id, state, task)


def _artist_entry_by_name(cfg, artist_name):
    """Return the config artist dict for ``artist_name`` (or None)."""
    want = str(artist_name or "").strip().casefold()
    for a in (cfg or {}).get("artists", []):
        if isinstance(a, dict) and str(a.get("name") or "").strip().casefold() == want:
            return a
    return None


def _downloader_for(track_id, cfg, artist_name):
    """Effective downloader key for a track.

    - A ``zvuk-`` prefixed track id can ONLY be served by Zvuk -> "zvuk".
    - Otherwise an explicit per-artist ``downloader`` wins over the global one.
    """
    if str(track_id or "").startswith("zvuk-"):
        return "zvuk"
    entry = _artist_entry_by_name(cfg, artist_name)
    return dl_mod.resolve_downloader(cfg=cfg, artist=entry)


def artist_folder_path(cfg, artist_name):
    """Pure path of an artist's folder (0.5.73 «Открыть папку артиста»):
    the same rules the downloader builds folders by (save_folder + the
    artist's genre_path categories + sanitized name), but NO makedirs and
    no album level — the caller decides what to do with the path."""
    genre_path = ""
    entry = _artist_entry_by_name(cfg, artist_name)
    if entry:
        genre_path = entry.get("genre_path", "")
    base = cfg.get("save_folder", "downloads")
    if genre_path:
        parts = ([base] + [p.strip() for p in genre_path.split("/") if p.strip()]
                 + [_sanitize(artist_name)])
    else:
        parts = [base, _sanitize(artist_name)]
    return os.path.normpath(os.path.join(*parts))


def _build_folder(cfg, artist_name, album_name):
    folder = os.path.join(artist_folder_path(cfg, artist_name),
                          _sanitize(album_name))
    os.makedirs(folder, exist_ok=True)
    return folder


def _zvuk_download(track_id, out_no_ext, album_name, artist_name, track_name, dur, cfg, spotify_id=None):
    """Download a zvuk- track directly. Returns a result dict for callers that
    need one (force path); raises on failure for callers that handle it inline."""
    from . import zvuk as zv_mod
    zv = zv_mod.ZvukSource(token=(cfg.get("zvuk_token") or "").strip() or None,
                           proxy=(cfg.get("proxy") or "").strip() or None)
    if (cfg.get("zvuk_token") or "").strip():
        # Honour the user's audio_quality setting: _QUALITY_MAP exists exactly
        # to translate it into a Zvuk stream quality. Hardcoding "high" here
        # meant flac/lossless silently downloaded as high, with no warning
        # either — the warning threshold below was derived from the same
        # hardcoded value.
        quality = zv_mod._QUALITY_MAP.get(
            str(cfg.get("audio_quality", "320")).lower(), "high")
    else:
        # Anonymous access only ever gets mid, so asking for more just wastes
        # a request that Zvuk will refuse.
        quality = "mid"
    zv.download_audio(track_id, out_no_ext, quality=quality, cfg=cfg)
    got = getattr(zv, "last_quality", None)
    if got and str(got) != str(zv_mod._QUALITY_MAP.get(str(quality).lower(), "high")):
        status.log.warning(
            "Zvuk: трек %s - %s отдан в качестве '%s' вместо '%s' "
            "(высокое качество недоступно для текущей подписки/токена)",
            artist_name, track_name, got, quality)
    final = out_no_ext + ".mp3"
    tags_mod.tag_mp3(final, artist_name, track_name, album_name,
                     cover_url=covers_mod.get_cover_url(artist_name,
                                                        album_name, cfg))
    # youtube_id stays EMPTY for Zvuk files: the column means a YouTube
    # video id — a zvuk id there built watch?v=zvuk-… links in the UI
    # and could shadow a same-named YT track's real link (0.5.78).
    db_mod.add_track(artist_name, track_name, spotify_id or track_id, "", final, dur)
    from . import library as lib_mod
    lib_mod.update_track_status(artist_name, album_name, track_id, downloaded=True, no_match=False, error_code="")
    status.inc("downloaded")
    return final


def _artist_channels(spot_artist, cfg):
    """The artist's configured YouTube channel(s) — the search zone.

    Empty when the artist has none: the global YouTube search is then used
    as before. The metadata page stays the source of truth for the catalog;
    channels only constrain where the audio is looked for.

    Every entry is NORMALIZED at read time (0.5.68): a canonical channel
    link is kept, a VIDEO link (watch/shorts/youtu.be — saved by hand or by
    an older UI) is resolved to its channel once (cached), anything else is
    dropped with a warning — a raw watch URL used to make the whole zone
    empty («normalize_channel_input» rejected it → nothing was ever found
    «с какого-то перепугу»)."""
    want = str(spot_artist or "").strip().casefold()
    for a in cfg.get("artists", []):
        if isinstance(a, dict) and str(a.get("name") or "").strip().casefold() == want:
            raw = a.get("youtube_channels") or []
            if isinstance(raw, str):
                raw = [raw]
            out = []
            for ch in raw:
                ch = str(ch or "").strip()
                if not ch:
                    continue
                canon = yt_mod.normalize_channel_input(ch)
                if canon:
                    if canon not in out:
                        out.append(canon)
                    continue
                parsed = yt_mod.normalize_manual_track_url(ch)
                if parsed and parsed[0] == "youtube":
                    channel = yt_mod.fetch_video_channel(parsed[1], cfg)
                    if channel and channel not in out:
                        out.append(channel)
                    elif not channel:
                        status.log.warning(
                            "Каналы %s: видео-ссылка %r не разрешена в "
                            "канал (сеть/извлечение) — пропущена",
                            spot_artist, ch)
                    continue
                status.log.warning(
                    "Каналы %s: значение %r не похоже на канал YouTube — "
                    "пропущено", spot_artist, ch)
            return out
    return []


def _pinned_track(tid, cfg):
    """The USER-PINNED source for THIS track (0.5.79) — (kind, id) or None.

    Set via /api/track/pin_source (config.json «manual_tracks»): e.g. the
    artist downloads from Zvuk overall but one track must come from an
    exact YouTube video. Ids are normalized at save time — no guessing."""
    m = (cfg.get("manual_tracks") or {}).get(str(tid or "")) or {}
    kind = str(m.get("source") or "")
    vid = str(m.get("id") or "").strip()
    if kind == "youtube" and vid:
        return ("youtube", vid)
    if kind == "zvuk" and vid:
        return ("zvuk", vid)
    return None


def _pinned_download(pinned, spot_artist, album_name, track_name, dur,
                     cfg, worker_id, spotify_id=None):
    """Download from the pinned source: the EXACT video/track the user
    chose — no search, no matcher. Raises on failure so callers fall back
    to the automatic flow. Counters: Zvuk counts inside _zvuk_download,
    YouTube here (mirroring the normal branches)."""
    kind, vid = pinned
    folder = _build_folder(cfg, spot_artist, album_name)
    out_no_ext = os.path.join(folder, _sanitize(track_name))
    # «Перезапиши этот файл»: changing the pin + 💥 must actually REPLACE
    # the old file. yt-dlp by default skips an existing target («has
    # already been downloaded») — the stale mp3 is removed first.
    stale = out_no_ext + ".mp3"
    if os.path.exists(stale):
        try:
            os.remove(stale)
            status.log.info("⚓ Перезаписываю %s закреплённым источником "
                            "(%s)", stale, vid)
        except OSError as e:
            status.log.warning("⚓ Не удалить старый файл %s: %s", stale, e)
    if kind == "zvuk":
        set_thread_state(worker_id, "downloading", f"⚓ Zvuk: {track_name}")
        return _zvuk_download(vid, out_no_ext, album_name, spot_artist,
                              track_name, dur, cfg, spotify_id=spotify_id)
    set_thread_state(worker_id, "downloading", f"⚓ YouTube: {track_name}")
    yt_mod.download_audio("https://www.youtube.com/watch?v=" + vid,
                          out_no_ext,
                          quality=str(cfg.get("audio_quality", "320")),
                          cfg=cfg)
    final = out_no_ext + ".mp3"
    tags_mod.tag_mp3(final, spot_artist, track_name, album_name,
                     cover_url=covers_mod.get_cover_url(spot_artist,
                                                        album_name, cfg))
    db_mod.add_track(spot_artist, track_name, spotify_id or vid, vid, final,
                     dur)
    from . import library as lib_mod
    lib_mod.update_track_status(spot_artist, album_name, spotify_id or vid,
                                downloaded=True, no_match=False,
                                error_code="")
    status.inc("downloaded")
    status.log.info("⚓ Закреплённое видео (%s): %s — %s", vid,
                    spot_artist, track_name)
    return final


def process_track(track, spot_artist, cfg, worker_id=1):
    status.set_log_artist(spot_artist)  # 0.5.82: group the log by artist
    if _stopped():
        set_thread_state(worker_id, "idle", "Остановлено")
        return

    track_name = track["name"]
    album_name = track.get("album_name", "Unknown Album")
    dur = track.get("duration_ms") or 0
    query = f"{spot_artist} {track_name}"

    # Quick local filter check FIRST — before the Zvuk branch too: the
    # Zvuk path used to download before the filter ran, so slowed/karaoke
    # variants that the stop list would have refused were downloaded anyway.
    blacklist_l = [b.lower().strip() for b in (cfg.get("blacklist") or []) if b and b.strip()]
    query_l = query.lower()
    if any(b in query_l for b in blacklist_l):
        try:
            from . import library as lib_mod
            lib_mod.update_track_status(spot_artist, album_name, track["id"], downloaded=False, no_match=True, error_code="ERR-3")
        except Exception:
            pass
        status.log.info("Filter error (ERR-3): %s - %s", spot_artist, track_name)
        status.inc("failed")
        set_thread_state(worker_id, "idle", "⚠️ Фильтр: " + track_name)
        return

    # Pinned source (0.5.79): the user pinned THIS track to an exact
    # YouTube video / Zvuk track — no search, no matcher. On failure the
    # normal automatic flow still runs.
    pinned = _pinned_track(str(track.get("id") or ""), cfg)
    if pinned:
        try:
            _pinned_download(pinned, spot_artist, album_name, track_name,
                             dur, cfg, worker_id, spotify_id=track["id"])
            set_thread_state(worker_id, "idle", "✅ Готово: " + track_name)
            return
        except Exception as e:
            status.log.warning(
                "⚓ Закреплённый источник не удался для %s — %s: %s "
                "(дальше обычный поиск)", spot_artist, track_name, e)

    # Decide where to get the audio. zvuk- ids can only be served by Zvuk;
    # otherwise the per-artist/global downloader decides (youtube default).
    tid = str(track.get("id") or "")
    downloader = _downloader_for(tid, cfg, spot_artist)
    if downloader == "zvuk":
        from . import library as lib_mod
        set_thread_state(worker_id, "downloading", f"⬇️ Zvuk: {track_name}")
        folder = _build_folder(cfg, spot_artist, album_name)
        out_no_ext = os.path.join(folder, _sanitize(track_name))
        try:
            _zvuk_download(tid, out_no_ext, album_name, spot_artist, track_name, dur, cfg)
            status.log.info("Downloaded (Zvuk): %s - %s", spot_artist, track_name)
            set_thread_state(worker_id, "idle", f"✅ Готово: {track_name}")
            return
        except Exception as e:
            # Zvuk could not produce a stream (no token/subscription/geo/DRM).
            # Fall back to YouTube by name instead of failing the track outright.
            status.log.warning("Zvuk failed for %s - %s, trying YouTube: %s", spot_artist, track_name, e)
            set_thread_state(worker_id, "searching", f"🔍 YouTube (после Zvuk): {track_name}")
            # fall through to the YouTube path below

    # Update global status stage with Artist and Album name
    status.status["current_stage"] = f"Скачивание: {spot_artist} — {album_name}"

    set_thread_state(worker_id, "searching", f"🔍 Поиск: {track_name}")

    try:
        channels = _artist_channels(spot_artist, cfg)
        if channels:
            # The artist's own channels bound the search zone: no global
            # fallback, so a lookalike upload from an unrelated channel can
            # never be downloaded for this artist.
            status.log.info("Поиск по каналу артиста (%d шт.) для %s - %s",
                            len(channels), spot_artist, track_name)
            results = yt_mod.search_in_channels(channels, track_name, spot_artist,
                                                limit=25, cfg=cfg,
                                                album_name=track.get("album_name"))
            if not results:
                status.log.warning("В каналах артиста %s ничего похожего на %r не найдено "
                                   "(глобальный поиск отключён)", spot_artist, track_name)
        else:
            results = yt_mod.search_youtube(query, limit=25, cfg=cfg)
    except Exception as e:
        if _stopped():
            set_thread_state(worker_id, "idle", "Остановлено")
            return
        status.log.error("YouTube search failed for %s - %s: %s",
                         spot_artist, track_name, e)
        status.inc("failed")
        
        # Mark as no_match with ERR-5 (Search Error)
        try:
            from . import library as lib_mod
            lib_mod.update_track_status(spot_artist, album_name, track["id"], downloaded=False, no_match=True, error_code="ERR-5")
        except Exception:
            pass
            
        set_thread_state(worker_id, "error", "❌ Ошибка поиска")
        return

    if _stopped():
        set_thread_state(worker_id, "idle", "Остановлено")
        return

    best, err_code = mat_mod.find_best_match(
        results, dur, track_name, spot_artist,
        cfg["blacklist"], cfg["duration_tolerance_sec"],
        cfg["fallback_to_closest"],
        album_name=track.get("album_name"),
    )
    if not best:
        status.log.warning("No suitable YouTube match for %s - %s (Code: %s)",
                           spot_artist, track_name, err_code)
        status.inc("failed")

        # Mark as no_match with the actual err_code from find_best_match
        try:
            from . import library as lib_mod
            lib_mod.update_track_status(spot_artist, album_name, track["id"], downloaded=False, no_match=True, error_code=err_code or "ERR-1")
        except Exception:
            pass

        set_thread_state(worker_id, "idle", "⚠️ Нет совпадений")
        return

    if _stopped():
        set_thread_state(worker_id, "idle", "Остановлено")
        return

    album_name = track.get("album_name", "Unknown Album")

    folder = _build_folder(cfg, spot_artist, album_name)
    base = _sanitize(track_name)
    out_no_ext = os.path.join(folder, base)

    set_thread_state(worker_id, "downloading", f"⬇️ Скачивание: {track_name}")

    def _progress_hook(d):
        if _stopped():
            raise RuntimeError("Stop requested")
        try:
            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                pct = round(done * 100.0 / total, 1) if total else None
                status.set_thread_progress(worker_id, {
                    "percent": pct,
                    "downloaded_bytes": done,
                    "total_bytes": total,
                    "speed": d.get("speed"),
                    "eta": d.get("eta"),
                })
            elif st == "finished":
                set_thread_state(worker_id, "processing",
                                 f"⚙️ Конвертация: {track_name}")
        except Exception:
            pass

    # YouTube refuses particular videos ("This video is not available",
    # region/embed blocks, takedowns) even though the TRACK exists — fall
    # through to the next candidate from the ranked search results.
    pool, _pool_err = mat_mod.rank_matches(
        results, dur, track_name, spot_artist,
        cfg["blacklist"], cfg["duration_tolerance_sec"],
        cfg["fallback_to_closest"],
        album_name=track.get("album_name"),
    )
    used = None
    last_err = None
    for cand in pool[:3]:
        if _stopped():
            set_thread_state(worker_id, "idle", "Остановлено")
            return
        try:
            if os.path.exists(out_no_ext + ".mp3"):
                os.remove(out_no_ext + ".mp3")   # stale partial from a failed try
        except OSError:
            pass
        try:
            yt_mod.download_audio(
                cand.get("webpage_url") or cand.get("url"),
                out_no_ext, cfg["audio_quality"],
                progress_hook=_progress_hook,
                cfg=cfg,
            )
            used = cand
            break
        except Exception as e:
            if _stopped():
                set_thread_state(worker_id, "idle", "Остановлено")
                return
            last_err = e
            status.log.warning("Кандидат %s не скачался для %s - %s (%s) — "
                               "пробую следующий", cand.get("id"),
                               spot_artist, track_name, e)

    if used is None:
        status.log.error("Download failed for %s - %s: %s",
                         spot_artist, track_name, last_err)
        status.inc("failed")

        # Mark as no_match with ERR-4 (Download Error)
        try:
            from . import library as lib_mod
            lib_mod.update_track_status(spot_artist, album_name, track["id"], downloaded=False, no_match=True, error_code="ERR-4")
        except Exception:
            pass

        set_thread_state(worker_id, "error", "❌ Ошибка загрузки")
        return

    if _stopped():
        set_thread_state(worker_id, "idle", "Остановлено")
        return

    final = out_no_ext + ".mp3"
    tags_mod.tag_mp3(final, spot_artist, track_name, album_name,
                     cover_url=covers_mod.get_cover_url(spot_artist,
                                                        album_name, cfg),
                     source_url=used.get("webpage_url") or used.get("url"))
    db_mod.add_track(spot_artist, track_name, track["id"],
                     used["id"], final, dur)

    # Update status in library.json as well (success, clear errors)
    try:
        from . import library as lib_mod
        lib_mod.update_track_status(spot_artist, album_name, track["id"], downloaded=True, no_match=False, error_code="")
    except Exception as le:
        status.log.debug("Failed to update track downloaded status in library.json: %s", le)

    status.inc("downloaded")
    status.log.info("Downloaded: %s - %s", spot_artist, track_name)
    set_thread_state(worker_id, "idle", f"✅ Готово: {track_name}")


def _force_one(tm, cfg, worker_id):
    """Force-download a single track, ignoring downloaded/no_match flags.

    Returns a result dict {ok, track, message, error_code} so the UI can show
    the *actual* yt-dlp error (e.g. wrapper exit code 1) to the user.

    If the track came from Zvuk (`zvuk-` track id), download it directly from
    Zvuk instead of reaching for YouTube.

    Always resets the worker thread state before returning, so a finished
    (or failed) job never leaves the thread showing "busy / downloading".
    """
    spot_artist = tm["artist"]
    status.set_log_artist(spot_artist)  # 0.5.82: group the log by artist
    album_name = tm.get("album") or "Unknown Album"
    track_name = tm.get("track_name") or ""
    track_id = str(tm.get("track_id") or "")
    dur = tm.get("duration_ms") or 0

    from . import library as lib_mod

    def _run():
        pinned = _pinned_track(track_id, cfg)
        if pinned:
            try:
                _pinned_download(pinned, spot_artist, album_name,
                                 track_name, dur, cfg, worker_id,
                                 spotify_id=track_id)
                return {"ok": True, "track": track_name,
                        "message": f"⚓ Закреплённый источник "
                                   f"({pinned[0]}): {pinned[1]}"}
            except Exception as e:
                status.log.warning(
                    "⚓ Закреплённый источник не удался для %s — %s: %s "
                    "(дальше обычный форс-поток)", spot_artist, track_name, e)
        folder = _build_folder(cfg, spot_artist, album_name)
        out_no_ext = os.path.join(folder, _sanitize(track_name))

        # --- Zvuk direct download (no YouTube) ---
        downloader = _downloader_for(track_id, cfg, spot_artist)
        zvuk_error = ""
        if downloader == "zvuk":
            set_thread_state(worker_id, "downloading", "⬇️ Форс (Zvuk): " + track_name)
            try:
                _zvuk_download(track_id, out_no_ext, album_name, spot_artist, track_name, dur, cfg)
                return {"ok": True, "track": track_name, "message": "Скачано (Zvuk)", "error_code": ""}
            except Exception as e:
                zvuk_error = str(e)
                status.log.warning("Zvuk force-download failed for %s - %s, trying YouTube: %s",
                                   spot_artist, track_name, zvuk_error)
                set_thread_state(worker_id, "searching", "🔍 YouTube (после Zvuk): " + track_name)

        set_thread_state(worker_id, "searching", "🔍 Форс-поиск: " + track_name)
        try:
            channels = _artist_channels(spot_artist, cfg)
            if channels:
                status.log.info("Форс-поиск по каналу артиста (%d шт.) для %s - %s",
                                len(channels), spot_artist, track_name)
                results = yt_mod.search_in_channels(channels, track_name, spot_artist,
                                                    limit=25, cfg=cfg,
                                                    album_name=album_name)
            else:
                results = yt_mod.search_youtube(f"{spot_artist} {track_name}", limit=25, cfg=cfg)
        except Exception as e:
            msg = "Ошибка поиска: %s" % e
            if zvuk_error:
                msg += " (Zvuk: %s)" % zvuk_error
            return {"ok": False, "track": track_name, "message": msg, "error_code": "ERR-5"}
        if not results:
            msg = ("В каналах артиста ничего похожего не найдено "
                   "(глобальный поиск отключён)" if channels
                   else "YouTube: не найдено результатов по запросу «%s»" % (
                       f"{spot_artist} {track_name}",))
            if zvuk_error:
                msg += " (Zvuk: %s)" % zvuk_error
            return {"ok": False, "track": track_name, "message": msg, "error_code": "ERR-1"}

        pool, err_code = mat_mod.rank_matches(
            results, dur, track_name, spot_artist,
            cfg.get("blacklist", []), cfg.get("duration_tolerance_sec", 15),
            cfg.get("fallback_to_closest", False),
            album_name=album_name,
        )
        if not pool:
            # Forced mode: still attempt the first hits instead of failing the match step.
            pool = results[:3]

        set_thread_state(worker_id, "downloading", "⬇️ Форс: " + track_name)
        used = None
        last_err = None
        for cand in pool[:3]:
            try:
                if os.path.exists(out_no_ext + ".mp3"):
                    os.remove(out_no_ext + ".mp3")   # stale partial
            except OSError:
                pass
            try:
                yt_mod.download_audio(
                    cand.get("webpage_url") or cand.get("url"),
                    out_no_ext, cfg.get("audio_quality", "320"), cfg=cfg,
                )
                used = cand
                break
            except Exception as e:
                last_err = e
                status.log.warning("Форс: кандидат %s не скачался для %s - %s "
                                   "(%s) — пробую следующий", cand.get("id"),
                                   spot_artist, track_name, e)
        if used is None:
            lib_mod.update_track_status(spot_artist, album_name, track_id, downloaded=False, no_match=False, error_code="ERR-4")
            status.inc("failed")
            msg = str(last_err) if last_err else "не найдено подходящих результатов"
            if zvuk_error:
                msg += " (Zvuk: %s)" % zvuk_error
            return {"ok": False, "track": track_name, "message": msg, "error_code": "ERR-4"}

        final = out_no_ext + ".mp3"
        tags_mod.tag_mp3(final, spot_artist, track_name, album_name,
                         cover_url=covers_mod.get_cover_url(spot_artist,
                                                            album_name, cfg),
                         source_url=used.get("webpage_url") or used.get("url"))
        db_mod.add_track(spot_artist, track_name, track_id, used.get("id", ""), final, dur)
        lib_mod.update_track_status(spot_artist, album_name, track_id, downloaded=True, no_match=False, error_code="")
        status.inc("downloaded")
        return {"ok": True, "track": track_name, "message": "Скачано (в обход Zvuk)", "error_code": ""}

    try:
        res = _run()
    except Exception as e:
        status.log.error("Force-download unexpected error for %s - %s: %s",
                         spot_artist, track_name, e)
        status.inc("failed")
        res = {"ok": False, "track": track_name, "message": str(e), "error_code": "ERR-4"}

    # Always release the worker thread: never leave it "busy" after finishing.
    if res.get("ok"):
        set_thread_state(worker_id, "idle", f"✅ Форс: {track_name}")
    else:
        set_thread_state(worker_id, "idle", f"❌ Форс: {track_name} — {res.get('message', '')[:80]}")
    return res


def manual_download(kind, track_id, artist_name, track_name, cfg):
    """Manual one-off download (0.5.67): a pasted YouTube or Zvuk link, run
    through the SAME pipelines as library downloads — pacing, proxy, tags
    with covers, tracks.db row, verifier-friendly layout.

    Returns ``{"ok": bool, "path"|"message": ..., "source": kind}``.
    The file lands in save_folder (optionally under the artist subfolder)
    with proper ID3 tags, so the library import/repair picks it up
    naturally."""
    track_name = str(track_name or "").strip() or "Ручная загрузка"
    artist_name = str(artist_name or "").strip()
    dur = 0
    save_folder = cfg.get("save_folder", "downloads")
    if not os.path.isabs(save_folder):
        save_folder = os.path.join(_cfg_base.BASE_DIR, save_folder)
    folder = save_folder
    if artist_name:
        folder = os.path.join(folder, _sanitize(artist_name))
    os.makedirs(folder, exist_ok=True)
    out_no_ext = os.path.join(folder, _sanitize(track_name))
    os.makedirs(os.path.dirname(out_no_ext), exist_ok=True)

    try:
        if kind == "zvuk":
            final = _zvuk_download(track_id, out_no_ext, None,
                                   artist_name or track_name, track_name,
                                   dur, cfg)
        else:
            yt_mod.download_audio(
                "https://www.youtube.com/watch?v=" + track_id, out_no_ext,
                quality=str(cfg.get("audio_quality", "320")), cfg=cfg)
            final = out_no_ext + ".mp3"
            if not os.path.exists(final):
                raise RuntimeError("yt-dlp не создал файл (проверьте "
                                   "ffmpeg/cookies/сеть)")
            tags_mod.tag_mp3(final, artist_name or track_name, track_name,
                             None, cover_url=None)
            db_mod.add_track(artist_name or track_name, track_name,
                             "manual-yt-" + track_id, track_id, final, dur)
            status.inc("downloaded")
        status.log.info("Ручная загрузка (%s): %s — %s -> %s",
                        kind, artist_name or "—", track_name, final)
        return {"ok": True, "path": final, "source": kind}
    except Exception as e:
        if status.status.get("stop_requested"):
            return {"ok": False, "message": "Остановлено пользователем",
                    "source": kind}
        status.log.warning("Ручная загрузка не удалась (%s): %s — %s",
                           kind, artist_name or "—", track_name, e)
        return {"ok": False, "message": str(e), "source": kind}


def force_download_tracks(tasks, cfg, worker_id=100):
    """Force-download a list of track tasks (built by library.collect_download_tasks).

    Runs in a background job and returns the per-track results *in task order*
    so the caller can surface the real downloader error to the user. Tasks run
    concurrently on ``download_threads`` pool workers (the same threads the
    scan uses), each labeled with its own worker id in the UI.

    Default ``worker_id`` is 100 (0.5.70): a force job may now run DURING a
    scan, and ids 1..N belong to the scan's own workers — force labels go to
    100+ so they never clobber the scan's thread states.
    """
    tasks = list(tasks or [])
    results = [None] * len(tasks)
    workers = max(1, int(cfg.get("download_threads", 4) or 1))
    pool = None
    try:
        if not tasks:
            return []
        if workers == 1:
            # Single-threaded: keep the simple, fully ordered path.
            for i, tm in enumerate(tasks):
                if _stopped():
                    break
                results[i] = _run_force_task(tm, cfg, worker_id)
        else:
            pool = ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="force-dl")
            futures = {}
            wid_cycle = 0
            for i, tm in enumerate(tasks):
                if _stopped():
                    break
                wid = worker_id + (wid_cycle % workers)
                wid_cycle += 1
                futures[pool.submit(_force_one, tm, cfg, wid)] = (i, tm)
                set_thread_state(wid, "busy", f"Форс: {tm.get('track_name') or ''}")
            # Drain: as each future completes, file its result under the
            # task's own index so the caller sees the original order.
            pending = set(futures)
            while pending:
                if _stopped():
                    # Drop cancelled futures from the wait set — they never
                    # complete and would spin this loop forever.
                    for f in list(pending):
                        if f.cancel():
                            pending.discard(f)
                done, pending = cf_wait(pending, timeout=0.25)
                for f in done:
                    i, tm = futures[f]
                    try:
                        res = f.result()
                    except Exception as e:
                        res = {"ok": False, "track": tm.get("track_name") or "",
                               "message": str(e), "error_code": "ERR-4"}
                    results[i] = _run_force_task(tm, cfg, None, result=res)
    finally:
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except TypeError:  # Python < 3.9
                pool.shutdown(wait=False)
        # Whatever happened, no worker may stay "busy" after the job ends.
        for w in range(worker_id, worker_id + workers):
            set_thread_state(w, "idle", "✅ Форс-загрузка завершена")
        status.status["stop_requested"] = False
    return [r for r in results if r is not None]


def _run_force_task(tm, cfg, worker_id, result=None):
    """Log + status bookkeeping around one force-download result.

    ``result`` may be precomputed by a pool worker; ``worker_id`` is None then,
    since the worker already wrote its own thread state.
    """
    spot_artist = tm.get("artist") or ""
    track_name = tm.get("track_name") or ""
    # During a scan the scan's own stage text wins — force labels live in
    # the thread states (ids 100+), don't clobber the global stage line.
    if not status.status.get("running"):
        status.status["current_artist"] = spot_artist
        status.status["current_stage"] = f"Форс-загрузка: {spot_artist} — {track_name}"
    if worker_id is not None:
        res = _force_one(tm, cfg, worker_id)
    else:
        res = result if isinstance(result, dict) else {"ok": False, "message": "нет результата"}
    # A failed force-download is a failure: log it at WARNING like
    # every other failure in this module. It used to be INFO, so the
    # user's log showed a refusal at the same level as a success.
    _log = status.log.info if res.get("ok") else status.log.warning
    _log("Форс-загрузка %s — %s: %s", spot_artist, track_name, res.get("message"))
    return res


def _validate_downloaded(spot_artist, tracks, cfg):
    """«Файлы, скачанные в обход настроек»: downloaded tracks whose stored
    YouTube video is the wrong version (karaoke/минус live/other qualifier
    mismatch) are re-downloaded properly.

    Returns ``[(track, old_filepath)]`` pairs. Titles come from a cached
    flat metadata fetch; files without a db row (user's own) and zvuk
    downloads are never touched.
    """
    candidates = []
    for t in tracks:
        if _stopped():
            break
        if _pinned_track(str(t.get("id") or ""), cfg):
            continue   # the user pinned the exact source — never auto-replace
        row = db_mod.get_row_by_spotify_id(t.get("id"))
        if not row or not tags_mod.is_youtube_id(row.get("youtube_id")):
            continue
        candidates.append((t, row))
    if not candidates:
        return []

    bad = []

    def _check(pair):
        t, row = pair
        if _stopped():
            return None
        # A missing file has nothing to validate: the normal scan path
        # re-downloads it (is_downloaded no longer trusts stale rows) —
        # queueing it here too would race two downloads into one path.
        fp = row.get("filepath")
        if not fp or not os.path.exists(fp):
            return None
        title = yt_mod.fetch_video_title(row["youtube_id"], cfg)
        if not title:
            return None
        info = qualifiers.analyze(title, t.get("name"), spot_artist,
                                  t.get("album_name"))
        expected = qualifiers.expected_families(
            t.get("name"), t.get("album_name"), spot_artist)
        bad_version = info["drop"] \
            or qualifiers.penalty(info["families"], expected) > 0
        wrong_song = False
        if not bad_version:
            # A song by a completely different artist (the «Masked Wolf
            # вместо Bad Wolves» case): the title shares NOTHING with the
            # track name or the artist — replace it as well.
            try:
                wrong_song = mat_mod._overlap_tier(
                    title,
                    mat_mod._clean(t.get("name") or ""),
                    mat_mod._word_tokens(t.get("name") or ""),
                    mat_mod._clean(spot_artist),
                    mat_mod._word_tokens(spot_artist),
                ) >= 3
            except Exception:
                wrong_song = False
        if bad_version or wrong_song:
            status.log.warning(
                "Файл %s — %s скачан в обход текущих настроек (%s%s%s) — "
                "заменю нормальным при скачивании",
                spot_artist, t.get("name"), title[:60],
                " · без вокала" if info["drop"] else "",
                " · чужая песня" if wrong_song else "")
            return (t, row.get("filepath"))
        return None

    workers = min(4, max(1, len(candidates)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_check, candidates):
            if res:
                bad.append(res)
    return bad


def _stale_files_to_remove(replacements, spot_artist, cfg):
    """Old files replaced by a proper download (the new file already at the
    canonical path): only when the new one exists at a different location."""
    out = []
    for t, old_path in replacements:
        try:
            if not old_path or not os.path.exists(old_path):
                continue
            new_path = os.path.join(
                _build_folder(cfg, spot_artist, t.get("album_name") or ""),
                _sanitize(t.get("name") or "")) + ".mp3"
            if os.path.abspath(old_path) != os.path.abspath(new_path) \
                    and os.path.exists(new_path):
                out.append(old_path)
        except Exception:
            continue
    return out


def scan_artist(src, artist_entry, cfg):
    # The artist context (0.5.82/0.5.84) is set from the CONFIGURED name
    # right away — the resolution lines («Resolved artist by ID», «не
    # разрешён, ищу по имени») belong to the artist's group too; the
    # resolved name replaces it below.
    status.set_log_artist(
        artist_entry.get("name") if isinstance(artist_entry, dict)
        else str(artist_entry or ""))
    if _stopped():
        return

    if isinstance(artist_entry, dict):
        prio = getattr(src, "priority", "") or ""
        native_key = f"{prio}_id" if prio in ("spotify", "deezer", "yandex", "zvuk") else ""
        foreign_id = (artist_entry.get("spotify_id") or artist_entry.get("deezer_id")
                      or artist_entry.get("zvuk_id") or artist_entry.get("id"))
        if native_key and artist_entry.get(native_key):
            # The id that *belongs* to the configured source goes first: a
            # foreign id (spotify_id while the source is zvuk) would either
            # fail or be answered by the wrong platform.
            entry_id = artist_entry.get(native_key)
            last_resort_id = None
        elif native_key:
            # The configured source has no id of its own for this artist.
            # Handing a foreign id to get_artist would be answered by
            # whichever platform fits it - not necessarily the configured
            # source - so the source is searched by name first, with the
            # foreign id only as a last resort.
            entry_id = None
            last_resort_id = foreign_id
        else:
            entry_id = foreign_id
            last_resort_id = None
        entry_name = artist_entry.get("name", "")
        spotify_name = artist_entry.get("spotify_name")
    else:
        entry_id = None
        last_resort_id = None
        entry_name = artist_entry
        spotify_name = None

    status.status["current_stage"] = f"Разрешение артиста: {spotify_name or entry_name}"

    if entry_id:
        try:
            a = src.get_artist(entry_id)
            resolved = a["name"]
            artist_id = a["id"]
            status.log.info("Resolved artist by ID: %s (%s)", resolved, artist_id)
        except Exception as e:
            # The stored id belongs to another platform than the configured
            # source - a Spotify base62 id with music_source=zvuk, say. Giving
            # up here lost the artist entirely, even though its name is right
            # here and a name search resolves it fine.
            status.log.warning("Artist ID %s not resolvable on this source (%s) — "
                               "ищу по имени %r", entry_id, e, entry_name)
            a = src.search_artist(entry_name) if entry_name else None
            if not a:
                status.log.warning("Artist not found on source: %s", entry_name)
                status.inc("skipped")
                return
            resolved = a["name"]
            artist_id = a["id"]
            status.log.info("Resolved artist by name: %s (%s)", resolved, artist_id)
    else:
        # No id usable on the configured source (or none at all): search by
        # name on that source, then fall back to the stored foreign id.
        a = src.search_artist(entry_name) if entry_name else None
        if not a and last_resort_id:
            try:
                a = src.get_artist(last_resort_id)
                status.log.info("Resolved artist by ID: %s (%s)", a["name"], a["id"])
            except Exception as e:
                status.log.warning("Artist ID %s not resolvable on this source (%s)",
                                   last_resort_id, e)
        if not a:
            status.log.warning("Artist not found on source: %s", entry_name)
            status.inc("skipped")
            return
        resolved = a["name"]
        artist_id = a["id"]

    if _stopped():
        return

    spot_artist = spotify_name or resolved
    status.set_log_artist(spot_artist)  # 0.5.82: group the log by artist
    status.status["current_artist"] = spot_artist
    status.log.info("=== Scanning artist: %s ===", spot_artist)

    status.status["current_stage"] = f"Получение альбомов: {spot_artist}"
    albums = src.get_albums(artist_id, limit=cfg["max_albums_per_artist"], artist_name=spot_artist)
    status.log.info("Found %d albums/singles", len(albums))

    if _stopped():
        return

    # Automatically sync this artist's tree into library.json
    try:
        from . import library as lib_mod
        lib_mod.sync_artist_to_library(spot_artist, artist_id, albums, src, cfg)
    except Exception as se:
        status.log.debug("Auto metadata sync failed inside monitor: %s", se)

    # Sort albums: full albums ("album") first, then singles ("single")
    # This ensures we gather the track from the full album if it exists, rather than the single
    albums = sorted(albums, key=lambda x: 0 if x.get("album_type") == "album" else 1)

    status.status["current_stage"] = f"Сбор треков: {spot_artist} — подготовка..."
    seen = set()
    tracks = []
    # Normalized track name -> album it was first seen in (per artist).
    artist_names_seen = {}
    # Stop lists resolved ONCE, before any download thread starts: the
    # filters must run BEFORE the search/download («они же всё равно
    # отсеются» — так отсеются до скачивания, а не после).
    blacklist_l = [b.lower().strip() for b in (cfg.get("blacklist") or [])
                   if b and b.strip()]
    from . import library as lib_mod
    lib_data = lib_mod.load_library()
    
    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    def fetch_monitor_tracks_task(alb):
        alb_id = alb["id"]
        alb_name = alb.get("name", "Unknown Album")
        try:
            tracks_data = src.get_album_tracks(alb_id, album_name=alb_name, artist_name=spot_artist)
        except Exception as e:
            status.log.debug("Error getting album tracks in monitor: %s", e)
            tracks_data = []
        return alb_id, alb_name, tracks_data

    album_tracks_map = {}
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(fetch_monitor_tracks_task, alb): alb for alb in albums}
        completed = 0
        for fut in as_completed(futures):
            if _stopped():
                break
            completed += 1
            try:
                alb_id, alb_name, tracks_data = fut.result()
                status.status["current_stage"] = f"Сбор треков: {spot_artist} — ({completed}/{len(albums)} альбомов)..."
                album_tracks_map[alb_id] = (alb_name, tracks_data)
            except Exception:
                pass
                
    for al in albums:
        alb_id = al["id"]
        if alb_id in album_tracks_map:
            alb_name, tracks_data = album_tracks_map[alb_id]
            # У одного исполнителя не должно быть двух треков с одним
            # названием: Zvuk отдаёт одну песню пятью копиями в альбоме,
            # а релизы вида «Wretched and Divine» / «…: Ultimate Edition»
            # содержат одни и те же треки под разными id. Дедуп глобальный
            # по артисту: первая копия (полный альбом приоритетнее сингла,
            # далее порядок источника) живёт, остальные отбрасываются.
            for t in tracks_data:
                if _stopped():
                    break
                tid = t.get("id")
                if tid in seen:
                    continue
                seen.add(tid)
                name_key = _sanitize(t.get("name") or "").lower()
                if name_key and name_key in artist_names_seen:
                    status.log.info(
                        "Дубликат трека «%s» пропущен (уже есть в альбоме "
                        "«%s», копия из «%s»)", t.get("name"),
                        artist_names_seen[name_key], alb_name)
                    continue
                if name_key:
                    artist_names_seen[name_key] = alb_name

                t["album_name"] = alb_name

                # Skip if this track/album/artist is ignored
                if lib_mod.is_track_ignored(spot_artist, alb_name, tid, lib_data):
                    status.log.info("Skipping ignored track: %s - %s - %s", spot_artist, alb_name, t["name"])
                    continue

                # Stop lists FIRST: a blacklisted name never even enters the
                # download queue (marked ERR-3 in the tree, same as the
                # per-track filter).
                track_query_l = f"{spot_artist} {t.get('name') or ''}".lower()
                if any(b in track_query_l for b in blacklist_l):
                    status.log.info("Фильтр (стоп-лист, до скачивания): %s - %s",
                                    spot_artist, t.get("name"))
                    try:
                        lib_mod.update_track_status(
                            spot_artist, alb_name, tid, no_match=True,
                            error_code="ERR-3")
                    except Exception:
                        pass
                    continue

                # Vocal-stripped uploads (караоке/минус/instrumental) are
                # never downloaded regardless of the stop list (0.5.32).
                # The check compares the full name against its BASE (the
                # name without qualifier brackets): a track that NAMES
                # itself karaoke must not self-exempt — it is a variant of
                # the base song.
                full_name = t.get("name") or ""
                base_name = mat_mod._CLEAN_RE.sub(" ", full_name).strip() \
                    or full_name
                if base_name != full_name and qualifiers.analyze(
                        full_name, base_name, spot_artist, alb_name)["drop"]:
                    status.log.info("Без вокала (караоке/минус) пропущен "
                                    "до скачивания: %s - %s",
                                    spot_artist, full_name)
                    continue

                tracks.append(t)

    if _stopped():
        return

    status.log.info("Total unique tracks: %d", len(tracks))
    # Build a set of normalized track names currently on disk for this artist (any folder)
    disk_track_names = set()
    sanitized_art = _sanitize(spot_artist)
    artist_dir = os.path.join(cfg["save_folder"], sanitized_art)
    
    # Retrieve genre_path of spot_artist from config
    genre_path = ""
    for a in cfg.get("artists", []):
        if isinstance(a, dict) and a.get("name") == spot_artist:
            genre_path = a.get("genre_path", "")
            break
            
    if genre_path:
        path_parts = [cfg["save_folder"]] + [p.strip() for p in genre_path.split("/") if p.strip()] + [sanitized_art]
        target_artist_dir = os.path.join(*path_parts)
    else:
        target_artist_dir = artist_dir
        
    # Check general save folder
    if os.path.exists(cfg["save_folder"]):
        for f in os.listdir(cfg["save_folder"]):
            if f.lower().endswith(".mp3") and f.lower().startswith(sanitized_art.lower() + " - "):
                prefix_len = len(sanitized_art) + 3
                t_name = f[prefix_len:-4]
                disk_track_names.add(_sanitize(t_name).lower())
                
    # Check artist subfolders
    if os.path.exists(artist_dir):
        for root, dirs, files in os.walk(artist_dir):
            for f in files:
                if f.lower().endswith(".mp3"):
                    t_name = f[:-4]
                    if t_name.lower().startswith(sanitized_art.lower() + " - "):
                        t_name = t_name[len(sanitized_art) + 3:]
                    disk_track_names.add(_sanitize(t_name).lower())
                    
    # Check new nested target artist subfolders
    if target_artist_dir != artist_dir and os.path.exists(target_artist_dir):
        for root, dirs, files in os.walk(target_artist_dir):
            for f in files:
                if f.lower().endswith(".mp3"):
                    t_name = f[:-4]
                    if t_name.lower().startswith(sanitized_art.lower() + " - "):
                        t_name = t_name[len(sanitized_art) + 3:]
                    disk_track_names.add(_sanitize(t_name).lower())

    # Any OTHER folder named after the artist anywhere in the library (a
    # manual reorganization, an old genre root): its files also count as
    # present — otherwise the scan would duplicate them.
    try:
        known = {os.path.abspath(artist_dir), os.path.abspath(target_artist_dir)}
        for extra in lib_mod._map_artist_dirs(
                cfg.get("save_folder", "downloads")).get(
                    sanitized_art.lower(), []):
            if os.path.abspath(extra) in known or not os.path.isdir(extra):
                continue
            for root, dirs, files in os.walk(extra):
                for f in files:
                    if f.lower().endswith(".mp3"):
                        t_name = f[:-4]
                        if t_name.lower().startswith(sanitized_art.lower() + " - "):
                            t_name = t_name[len(sanitized_art) + 3:]
                        disk_track_names.add(_sanitize(t_name).lower())
    except Exception:
        pass

    new_tracks = []
    replacements = []   # (track, old_filepath): wrong-version files to replace
    for t in tracks:
        if _stopped():
            break
        status.inc("processed")

        # Check if downloaded in DB, or if the file exists ANYWHERE under this artist on disk
        norm_key = _sanitize(t["name"]).lower()
        if db_mod.is_downloaded(t["id"]) or (norm_key in disk_track_names):
            status.inc("skipped")
            continue

        status.inc("found")
        new_tracks.append(t)

    # «Загруженные в обход настроек»: a stored video of the wrong version
    # (karaoke/минус, a live or sped-up recording where the studio one
    # belongs) is replaced by a proper download during this scan.
    if cfg.get("replace_wrong_versions", True) and not _stopped():
        replacements = _validate_downloaded(spot_artist, tracks, cfg)
        queued = {t.get("id") for t in new_tracks}
        for t, _old in replacements:
            if t.get("id") in queued:
                continue   # already re-downloaded this scan — never twice
            new_tracks.append(t)

    if not new_tracks or _stopped():
        if replacements:
            status.log.info(
                "Nothing new for %s, но %d файл(ов) нуждаются в замене — "
                "скачиваю нормальные версии", spot_artist, len(replacements))
        else:
            status.log.info("Nothing new for %s", spot_artist)
        if not replacements or _stopped():
            return

    status.status["current_stage"] = f"Скачивание: {spot_artist} ({len(new_tracks)} шт.)"
    status.log.info("Downloading %d new tracks using %d thread(s)...",
                    len(new_tracks), cfg["download_threads"])

    workers = max(1, int(cfg["download_threads"]))
    
    # Use ThreadPoolExecutor with ability to cancel pending futures on stop
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = []
        for i, t in enumerate(new_tracks):
            if _stopped():
                break
            worker_id = (i % workers) + 1
            futures.append(executor.submit(process_track, t, spot_artist, cfg, worker_id))

        # Wait for completion, but check stop flag frequently
        while futures:
            if _stopped():
                # Cancel all pending (not yet started) futures immediately
                for f in futures:
                    f.cancel()
                break
            
            # Wait a short time for any future to complete
            done = []
            for f in futures:
                if f.done():
                    done.append(f)
            
            for f in done:
                futures.remove(f)
                try:
                    f.result()
                except Exception as e:
                    if not _stopped():
                        status.log.error("Worker error: %s", e)
                        status.inc("failed")
            
            if not done:
                time.sleep(0.3)  # Short sleep to avoid busy-waiting
    finally:
        # Don't wait for running threads — shut down immediately
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            executor.shutdown(wait=False)  # Python < 3.9 fallback

    # Reset worker states
    for w in range(1, workers + 1):
        set_thread_state(w, "idle", "Ожидание")

    # Replaced downloads have produced their canonical files: drop the old
    # wrong-version files (only where a new file actually exists elsewhere).
    stale = _stale_files_to_remove(replacements, spot_artist, cfg)
    for old in stale:
        try:
            os.remove(old)
            status.log.info("Старый файл заменён и удалён: %s",
                            os.path.basename(old))
        except OSError as e:
            status.log.warning("Не удалось удалить заменённый файл %s: %s",
                               old, e)


def run_scan(cfg):
    if status.status["running"]:
        return False
    status.reset_counters()
    status.status["running"] = True
    status.status["stop_requested"] = False
    status.status["last_scan"] = datetime.datetime.now().isoformat()
    status.status["current_stage"] = "Инициализация источника"

    workers = max(1, int(cfg.get("download_threads", 4)))
    for w in range(1, workers + 1):
        status.status["threads_info"][str(w)] = {
            "state": "idle", "task": "Ожидание", "progress": None,
        }

    try:
        return _run_scan_inner(cfg)
    finally:
        # running must NEVER stay True — a stuck flag made every added
        # artist's resolve job wait for a scan that had already died.
        is_stopped = _stopped()
        auth_failed = status.status.get("current_stage") == "Ошибка авторизации"
        status.status["running"] = False
        status.status["current_artist"] = ""
        status.status["stop_requested"] = False
        if not auth_failed:
            status.status["current_stage"] = \
                "⏹ Остановлено" if is_stopped else "✅ Завершено"
        for w in list(status.status["threads_info"]):
            status.status["threads_info"][w] = {
                "state": "idle",
                "task": "⏹ Остановлено" if is_stopped else "✅ Готово",
                "progress": None,
            }
        status.log.info("Scan finished. Downloaded: %d, Failed: %d",
                        status.status["downloaded"], status.status["failed"])


def _run_scan_inner(cfg):
    try:
        # The warm-up honours the global music_source ("auto" resolves there)
        # instead of always creating a Spotify client / Deezer client.
        src = src_mod.build_source(cfg_mod.artist_source_for_entry(None, cfg), cfg)
        src._auth()
    except Exception as e:
        status.log.error("Source authentication failed: %s", e)
        status.status["running"] = False
        status.status["current_stage"] = "Ошибка авторизации"
        return False

    # Bring existing downloads up to par: artist/title/album in ID3 tags
    # (repeated scans skip already-tagged files, so this is cheap).
    try:
        tags_mod.backfill_tags(cfg)
    except Exception as e:
        status.log.warning("Tag backfill failed (continuing): %s", e)

    for artist_entry in cfg["artists"]:
        if _stopped():
            break
        name = (artist_entry.get("spotify_name") or artist_entry.get("name")
                if isinstance(artist_entry, dict) else artist_entry)
        status.status["current_artist"] = name
        try:
            # The artist's own source choice ("auto" = follow music_source)
            # decides which platform is asked first for this artist.
            art_src_name = cfg_mod.artist_source_for_entry(artist_entry, cfg) \
                if isinstance(artist_entry, dict) \
                else cfg_mod.artist_source_for_entry(None, cfg)
            art_src = src_mod.build_source(art_src_name, cfg)
            art_src._auth()
            scan_artist(art_src, artist_entry, cfg)
        except Exception as e:
            status.log.error("Error while scanning %s: %s", name, e)

    # Automatically run check_library_files at the end of the scan to sort everything
    try:
        from . import library as lib_mod
        lib_mod.check_library_files(cfg)
    except Exception as e:
        status.log.debug("Auto-check and sort failed at end of scan: %s", e)

    # The common cleanup (running/stage/threads) lives in run_scan's finally,
    # so even an unexpected exception can never leave the flag stuck.
    return True

