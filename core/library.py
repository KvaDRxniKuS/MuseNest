import os
import re
import json
import logging
from . import config as cfg_mod
from . import source as src_mod
from . import status

_log = logging.getLogger("tracker")
_LIBRARY_PATH = os.path.join(cfg_mod.BASE_DIR, "data", "library.json")


def sanitize_name(name):
    bad = '<>:\"/\\|?*'
    out = []
    for ch in str(name):
        if ch in bad:
            continue
        out.append(ch)
    name = "".join(out).strip().rstrip(".")
    name = " ".join(name.split())
    return name[:180] or "untitled"


def _norm_artist_name(s):
    return " ".join("".join(ch for ch in str(s).casefold() if ch.isalnum() or ch.isspace()).split())


def _match_spotify_id(spotify_src, name):
    queries = []
    raw = (name or "").strip()
    if raw:
        queries.append(raw)
    compact = _norm_artist_name(raw)
    if compact and compact not in queries:
        queries.append(compact)
    best = None
    for q in queries:
        try:
            results = spotify_src.search_artists(q, limit=10)
        except Exception:
            continue
        if not results:
            continue
        nq = _norm_artist_name(q)
        for r in results:
            rn = _norm_artist_name(r.get("name") or "")
            if rn == nq:
                return r.get("id")
        if best is None:
            best = results[0].get("id")
    return best


def load_library():
    if not os.path.exists(_LIBRARY_PATH):
        return {"artists": []}
    try:
        with open(_LIBRARY_PATH, "r", encoding="utf-8") as f:
            lib = json.load(f)
            
        # Filter to only show artists that exist in config.json
        try:
            from . import config as cfg_mod
            cfg = cfg_mod.load_config()
            cfg_artist_names = {str(a.get("name") or "").lower().strip() for a in cfg.get("artists", []) if isinstance(a, dict)}
            
            filtered_artists = []
            changed = False
            for art in lib.get("artists", []):
                name = str(art.get("name") or "").lower().strip()
                if name in cfg_artist_names:
                    filtered_artists.append(art)
                else:
                    changed = True
            
            if changed:
                lib["artists"] = filtered_artists
                with open(_LIBRARY_PATH, "w", encoding="utf-8") as f:
                    json.dump(lib, f, indent=2, ensure_ascii=False)
        except Exception as filter_err:
            _log.warning("Failed to filter library by config artists: %s", filter_err)
            
        return lib
    except Exception as e:
        _log.error("Failed to load library.json: %s", e)
        return {"artists": []}


import threading
_LIB_LOCK = threading.Lock()
# Serialize wholes-library metadata resolution so concurrent background jobs and
# a running scan never clobber each other's config.json/library.json writes.
_UPDATE_LOCK = threading.RLock()


def _serialized(fn):
    def wrapper(*args, **kwargs):
        with _UPDATE_LOCK:
            return fn(*args, **kwargs)
    wrapper.__name__ = fn.__name__
    return wrapper


def save_library(lib):
    try:
        with open(_LIBRARY_PATH, "w", encoding="utf-8") as f:
            json.dump(lib, f, indent=2, ensure_ascii=False)
    except Exception as e:
        _log.error("Failed to save library.json: %s", e)


def update_track_status(artist_name, album_name, track_id, downloaded=None, no_match=None, error_code=None):
    with _LIB_LOCK:
        lib = load_library()
        updated = False
        for art in lib.get("artists", []):
            if str(art.get("name", "")).lower().strip() == str(artist_name).lower().strip():
                for alb in art.get("albums", []):
                    if str(alb.get("name", "")).lower().strip() == str(album_name).lower().strip():
                        for trk in alb.get("tracks", []):
                            if str(trk.get("id")).strip() == str(track_id).strip():
                                if downloaded is not None:
                                    trk["downloaded"] = downloaded
                                if no_match is not None:
                                    trk["no_match"] = no_match
                                if error_code is not None:
                                    trk["error_code"] = error_code
                                updated = True
                                break
        if updated:
            save_library(lib)


@_serialized
def _artist_root(save_folder, sanitized, genre):
    parts = [save_folder] + [p.strip() for p in (genre or "").split("/")
                             if p.strip()] + [sanitized]
    return os.path.abspath(os.path.join(*parts))


def _map_artist_dirs(save_folder):
    """One walk over the library: artist folder name (lowercase) -> paths.

    Only up to 3 levels below the save folder are considered — that matches
    how genre trees are laid out and keeps the walk cheap."""
    out = {}
    sf = os.path.abspath(save_folder)
    for root, dirs, _files in os.walk(sf):
        if root == sf:
            continue
        depth = os.path.relpath(root, sf).count(os.sep)
        if depth > 3:
            dirs[:] = []
            continue
        out.setdefault(os.path.basename(root).lower(),
                       []).append(os.path.abspath(root))
    return out


def _merge_tree(src_dir, dst_dir):
    """Move every file from src_dir into dst_dir, preserving the layout.

    A file that already exists at the destination is a duplicate (e.g. the
    track was re-downloaded into the new category before the old copy was
    moved): the NEWER file wins, the outdated one is dropped."""
    import shutil
    moved = 0
    for root, dirs, files in os.walk(src_dir):
        rel = os.path.relpath(root, src_dir)
        tgt = os.path.join(dst_dir, rel) if rel != "." else dst_dir
        for f in files:
            if f.startswith("."):
                continue
            os.makedirs(tgt, exist_ok=True)
            s = os.path.join(root, f)
            d = os.path.join(tgt, f)
            try:
                if os.path.exists(d):
                    if os.path.getmtime(s) > os.path.getmtime(d):
                        os.replace(s, d)
                        moved += 1
                    else:
                        os.remove(s)
                else:
                    shutil.move(s, d)
                    moved += 1
            except OSError:
                pass
    return moved


def _prune_tree_upward(src_dir, save_folder):
    """Remove the emptied source tree bottom-up (empty album dirs first),
    then the artist/genre dirs and any empty parents up to save_folder."""
    for root, dirs, _files in os.walk(src_dir, topdown=False):
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    d = src_dir
    while d != os.path.abspath(save_folder):
        try:
            if os.path.exists(d) and os.listdir(d):
                break
            if os.path.exists(d):
                os.rmdir(d)
            d = os.path.dirname(d)   # already gone -> keep climbing
        except OSError:
            break


def _relocate_artist(cfg, artist_name, new_genre, dir_map=None,
                     old_genre=None):
    """Move every folder named after ``artist_name`` into the canonical
    location for ``new_genre``: preserve the album layout, merge duplicates
    (newer file wins), rewrite tracks.db paths, prune emptied directories.

    Sources are located by walking the save folder — the move works even
    when ``old_genre`` in the config does not match the disk. Idempotent:
    the folder already in place -> nothing happens."""
    import shutil
    import sqlite3
    from . import db as db_mod

    zeros = {"moved": 0, "db_updated": 0, "dirs_removed": 0}
    save_folder = cfg.get("save_folder", "downloads")
    if not os.path.isdir(save_folder):
        return zeros
    sanitized = sanitize_name(artist_name)
    if not sanitized:
        return zeros

    new_root = _artist_root(save_folder, sanitized, new_genre)

    # Folders that legitimately belong to SOME config artist are never
    # sources: same-named artists in different genres must not steal each
    # other's files.
    taken = set()
    for a in cfg.get("artists", []):
        if isinstance(a, dict) and a.get("name"):
            taken.add(_artist_root(save_folder, sanitize_name(str(a["name"])),
                                   a.get("genre_path") or ""))

    if dir_map is None:
        dir_map = _map_artist_dirs(save_folder)
    sources = [p for p in dir_map.get(sanitized.lower(), [])
               if p != new_root and p not in taken and os.path.isdir(p)]
    if not sources:
        return zeros

    moved = 0
    for src in sources:
        moved += _merge_tree(src, new_root)
        _prune_tree_upward(src, save_folder)

    # tracks.db: rewrite stored paths that pointed into the moved folders.
    db_updated = 0
    old_roots = set()
    if (old_genre or "").strip() and (new_genre or "").strip():
        old_roots.add(_artist_root(save_folder, sanitized, old_genre))
    if (new_genre or "").strip():
        old_roots.add(_artist_root(save_folder, sanitized, ""))
    old_roots.discard(new_root)
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        c = conn.cursor()
        c.execute("SELECT id, filepath FROM tracks WHERE filepath IS NOT NULL")
        for rid, fpath in c.fetchall():
            try:
                p_abs = os.path.abspath(fpath)
                hit = None
                for src in sources:
                    if p_abs.startswith(src + os.sep) or p_abs == src:
                        hit = os.path.join(new_root,
                                           os.path.relpath(p_abs, src))
                        break
                if hit is None and old_roots:
                    # Self-heal stale rows: the file is gone from the stored
                    # (old) path but exists at the new canonical location.
                    for old_r in old_roots:
                        if ((p_abs.startswith(old_r + os.sep) or p_abs == old_r)
                                and not os.path.exists(p_abs)):
                            cand = os.path.join(
                                new_root, os.path.relpath(p_abs, old_r))
                            if os.path.exists(cand):
                                hit = cand
                            break
                if hit is not None:
                    c.execute("UPDATE tracks SET filepath=? WHERE id=?",
                              (hit, rid))
                    db_updated += 1
            except Exception:
                continue
        conn.commit()
        conn.close()
    except Exception as e:
        status.log.warning("Не удалось обновить пути в базе: %s", e)

    status.log.info("Перенос папки артиста «%s»: файлов %d, записей БД %d",
                    artist_name, moved, db_updated)
    return {"moved": moved, "db_updated": db_updated,
            "dirs_removed": len(sources)}


def move_artist_files(cfg, artist_name, old_genre=None, new_genre=None):
    """Physically move an artist's folder when their category changes.

    The UI category (config genre_path) used to drift from the disk: files
    stayed where they were downloaded while the card moved on, and the next
    scan re-downloaded everything into the new folder leaving duplicates in
    both places. This moves EVERY artist folder found under the save folder
    (any genre level) into the canonical location for the new genre."""
    return _relocate_artist(cfg, artist_name, new_genre, old_genre=old_genre)


def reconcile_artists_files(cfg):
    """Bring EVERY config artist's folder in line with their genre_path.

    Runs as part of the files-check job: even if a category change missed the
    physical move (an old UI page in the browser, a folder-level drag), the
    next check relocates the folders, merges re-downloaded duplicates (the
    newer file wins) and prunes the emptied directories."""
    zeros = {"moved": 0, "db_updated": 0, "dirs_removed": 0}
    save_folder = cfg.get("save_folder", "downloads")
    if not os.path.isdir(save_folder):
        return zeros
    dir_map = _map_artist_dirs(save_folder)
    if not dir_map:
        return zeros
    total = dict(zeros)
    seen = set()
    for a in cfg.get("artists", []):
        if not (isinstance(a, dict) and a.get("name")):
            continue
        name = str(a["name"]).strip()
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        res = _relocate_artist(cfg, name, a.get("genre_path") or "",
                               dir_map=dir_map)
        for k in total:
            total[k] += res.get(k, 0)
    return total


def move_genre_folder(cfg, old_path, new_path):
    """Physically relocate a whole category folder (folder drag&drop).

    Moves ``save_folder/<old_path>`` to ``save_folder/<new_path>`` preserving
    the inner artist/album layout, rewrites tracks.db paths, merges into an
    existing target (the newer file wins) and prunes emptied parents."""
    import shutil
    import sqlite3
    from . import db as db_mod

    zeros = {"moved": 0, "db_updated": 0, "dirs_removed": 0}
    save_folder = os.path.abspath(cfg.get("save_folder", "downloads"))
    if not os.path.isdir(save_folder):
        return zeros

    def _parts(p):
        return [s.strip() for s in str(p or "").replace("\\", "/").split("/")
                if s.strip()]

    src_parts, dst_parts = _parts(old_path), _parts(new_path)
    if not src_parts or not dst_parts or src_parts == dst_parts:
        return zeros
    src_dir = os.path.abspath(os.path.join(save_folder, *src_parts))
    dst_dir = os.path.abspath(os.path.join(save_folder, *dst_parts))
    inside = (os.path.commonpath([save_folder, src_dir]) == save_folder
              and os.path.commonpath([save_folder, dst_dir]) == save_folder)
    if (not inside or src_dir == save_folder or dst_dir == save_folder
            or src_dir == dst_dir or not os.path.isdir(src_dir)):
        return zeros

    moved = 0
    if not os.path.exists(dst_dir):
        os.makedirs(os.path.dirname(dst_dir), exist_ok=True)
        try:
            shutil.move(src_dir, dst_dir)
            for _r, _d, fs in os.walk(dst_dir):
                moved += len([f for f in fs if not f.startswith(".")])
        except OSError:
            return zeros
    else:
        moved = _merge_tree(src_dir, dst_dir)
    _prune_tree_upward(src_dir, save_folder)

    # tracks.db: rewrite stored paths that pointed into the moved folder.
    db_updated = 0
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        c = conn.cursor()
        c.execute("SELECT id, filepath FROM tracks WHERE filepath IS NOT NULL")
        for rid, fpath in c.fetchall():
            try:
                p_abs = os.path.abspath(fpath)
                if p_abs.startswith(src_dir + os.sep) or p_abs == src_dir:
                    c.execute("UPDATE tracks SET filepath=? WHERE id=?",
                              (os.path.join(dst_dir,
                                            os.path.relpath(p_abs, src_dir)),
                               rid))
                    db_updated += 1
            except Exception:
                continue
        conn.commit()
        conn.close()
    except Exception as e:
        status.log.warning("Не удалось обновить пути в базе: %s", e)

    status.log.info("Перенос папки категории «%s» → «%s»: файлов %d, "
                    "записей БД %d", old_path, new_path, moved, db_updated)
    return {"moved": moved, "db_updated": db_updated, "dirs_removed": 1}


def _audio_duration_seconds(path):
    """Actual audio length in seconds via mutagen (mp3/flac/m4a/…); None
    when the file is unreadable, empty or mutagen is unavailable — the
    caller must treat None as «no confident verdict»."""
    try:
        from mutagen import File as _mutagen_file
    except ImportError:
        return None
    try:
        m = _mutagen_file(path)
        if m is None or getattr(m, "info", None) is None:
            return None
        return float(m.info.length)
    except Exception:
        return None


# Duration thresholds live in core/verifier.py now (0.5.63) — the repair
# stage verifies through verify_file().

def attach_source_urls(lib):
    """Annotate tree tracks with the DOWNLOADER page link (0.5.66): the
    YouTube watch page (from tracks.db youtube_id) or the Zvuk track page
    (zvuk- ids are self-describing) — the UI shows it as a button, so the
    user doesn't open an mp3 in a text editor to pull the link out.
    Mutates and returns lib; the newest db row wins per (artist, track)."""
    import sqlite3
    from . import db as db_mod
    from . import tags as tags_mod
    try:
        manual_map = dict(cfg_mod.load_config().get("manual_tracks") or {})
    except Exception:
        manual_map = {}
    yt_map = {}
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        cur = conn.cursor()
        # Only genuine YouTube ids feed the map: Zvuk downloads store their
        # own (zvuk-/numeric) id in the same column — letting one through
        # would build watch?v=zvuk-123456 for a same-named YT track (0.5.78).
        cur.execute("SELECT artist, track, youtube_id FROM tracks "
                    "WHERE youtube_id IS NOT NULL AND youtube_id != '' "
                    "ORDER BY downloaded_at DESC")
        for artist, track, ytid in cur.fetchall():
            if not tags_mod.is_youtube_id(ytid):
                continue
            key = (str(artist or "").lower().strip(),
                   str(track or "").lower().strip())
            yt_map.setdefault(key, str(ytid))
        conn.close()
    except Exception:
        pass
    with _LIB_LOCK:
        for art in lib.get("artists", []):
            art_key = str(art.get("name") or "").lower().strip()
            for alb in art.get("albums", []):
                for trk in alb.get("tracks", []):
                    tid = str(trk.get("id") or "")
                    pin = manual_map.get(tid) or {}
                    if pin.get("id"):
                        if pin.get("source") == "youtube":
                            trk["pinned_url"] = ("https://www.youtube.com"
                                                 "/watch?v=" + str(pin["id"]))
                        elif pin.get("source") == "zvuk":
                            trk["pinned_url"] = ("https://zvuk.com/track/"
                                                 + str(pin["id"]))
                        trk["pinned_source"] = str(pin.get("source") or "")
                        if trk.get("pinned_url") and not trk.get("source_url"):
                            trk["source_url"] = trk["pinned_url"]
                            trk["source"] = trk["pinned_source"]
                    if tid.startswith("zvuk-"):
                        num = tid[len("zvuk-"):]
                        if num.isdigit():
                            trk["source_url"] = "https://zvuk.com/track/" + num
                            trk["source"] = "zvuk"
                        continue
                    ytid = yt_map.get(
                        (art_key, str(trk.get("name") or "").lower().strip()))
                    if ytid:
                        trk["source_url"] = \
                            "https://www.youtube.com/watch?v=" + ytid
                        trk["source"] = "youtube"
    return lib


def _live_stoplisted(title, artist_name, blacklist_l):
    """Would the STOP rules refuse this track name TODAY?

    The user's blacklist (substring, lower) OR a vocal-stripped/qualifier
    variant («Song (Karaoke Version)»). Live (not the stored ERR-3) so a
    stop-list edit recalculates percentages immediately, without waiting
    for a scan. Shared by the totals and the repair stage 3."""
    t_l = str(title or "").lower()
    if any(b in t_l for b in (blacklist_l or [])):
        return True
    base = re.sub(r"\(.*?\)|\[.*?\]", " ", str(title or "")).strip()
    if not base or base == title:
        return False
    try:
        from . import qualifiers
        return bool(qualifiers.analyze(title, base, artist_name)["drop"])
    except Exception:
        return False


def library_totals():
    """Aggregate «Всего» (0.5.62): of EVERY track of EVERY artist —
    how many are in the library (downloaded), how many were skipped by
    the stop lists (ERR-3: the user's blacklist AND the builtin
    karaoke/минус/concert rules — the matcher marks both ERR-3), how many
    died to errors (each code broken out) and how many are still pending
    (no verdict yet). The truth lives in the tree: the scan counters
    («Скачано», «Пропущено») reset each scan, this does not.

    0.5.63: ``by_artist`` carries per-artist stats + percent — «сколько
    процентов скачано ЗА ВЫЧЕТОМ пропущенных по стоп-листам»: 100 % when
    every track that survives the stop rules is on disk. Stop-list
    classification is LIVE (current config), so editing the blacklist
    recalculates without waiting for a scan. Only non-downloaded
    stop-listed tracks leave the denominator — a downloaded file that
    would be refused today stays «downloaded» until «Сверить файлы»
    removes it (0.5.49/0.5.59)."""
    try:
        cfg = cfg_mod.load_config()
    except Exception:
        cfg = {}
    blacklist_l = [b.lower().strip()
                   for b in (cfg.get("blacklist") or []) if b and b.strip()]

    with _LIB_LOCK:
        lib = load_library()
    total = downloaded = stop = err = pending = 0
    err_by_code = {}
    by_artist = {}
    for art in lib.get("artists", []):
        art_name = str(art.get("name") or "").strip()
        a = by_artist.setdefault(art_name, {
            "total": 0, "downloaded": 0, "stoplist": 0, "errors": 0,
            "pending": 0})
        for alb in art.get("albums", []):
            for trk in alb.get("tracks", []):
                total += 1
                a["total"] += 1
                if trk.get("downloaded"):
                    downloaded += 1
                    a["downloaded"] += 1
                    continue
                code = str(trk.get("error_code") or "").strip()
                if code == "ERR-3" or _live_stoplisted(
                        trk.get("name"), art_name, blacklist_l):
                    stop += 1
                    a["stoplist"] += 1
                elif code:
                    err += 1
                    a["errors"] += 1
                    err_by_code[code] = err_by_code.get(code, 0) + 1
                else:
                    pending += 1
                    a["pending"] += 1
        eligible = a["total"] - a["stoplist"]
        a["eligible"] = eligible
        a["percent"] = round(100 * a["downloaded"] / eligible) \
            if eligible > 0 else 100
    return {"total": total, "downloaded": downloaded, "stoplist": stop,
            "errors": err, "err_by_code": err_by_code, "pending": pending,
            "by_artist": by_artist}


_TOTALS_CACHE = {"key": None, "data": None}


def library_totals_cached():
    """library_totals() memoised by library.json's AND config.json's
    (mtime_ns, size): the /api/status poll runs every 2 s and the tree
    walk would parse the whole JSON each time; a changed library — or a
    changed stop list (percentages must recalc) — recomputes at once."""
    key_parts = []
    for path in (_LIBRARY_PATH, cfg_mod.CONFIG_PATH):
        try:
            st = os.stat(path)
            key_parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            key_parts.append(None)
    key = tuple(key_parts)
    if _TOTALS_CACHE["key"] != key or _TOTALS_CACHE["data"] is None:
        _TOTALS_CACHE["data"] = library_totals()
        _TOTALS_CACHE["key"] = key
    return _TOTALS_CACHE["data"]


def repair_library_files(cfg):
    """«Кнопка сканирования папки чинит всё»: apply the dedup rules to an
    EXISTING library without any source access.

    1. Same-named tracks per artist in the tree (0.5.41): releases like
       «Wretched and Divine» / «…: Ultimate Edition» still carrying the
       same song twice lose the extra copies (full album > single).
    2. Same-named files per artist on disk: a track may exist in two album
       folders (the original album AND the Ultimate Edition copy). The
       keeper is the file in the album the (deduped) tree says the track
       lives in; otherwise the newest one. The rest is deleted and the
       tracks.db rows are re-pointed at the keeper — no pointless
       re-downloads afterwards.
    3. Stop-list cleanup: tracks whose NAME matches the user's blacklist
       (слowed/karaoke…) or which are vocal-stripped variants (0.5.32) and
       were downloaded before these rules existed are DELETED — the file,
       the tracks.db row (so the track becomes eligible for a clean
       re-download) and the tree status is reset for a future download."""
    import sqlite3
    from . import db as db_mod
    from . import qualifiers

    stats = {"tracks_deduped": 0, "files_deduped": 0, "db_updated": 0}
    stats["blacklist_deleted"] = 0
    save_folder = cfg.get("save_folder", "downloads")
    blacklist_l = [b.lower().strip()
                   for b in (cfg.get("blacklist") or []) if b and b.strip()]

    def _name_blacklisted(title):
        if not blacklist_l:
            return False
        t_l = str(title or "").lower()
        return any(b in t_l for b in blacklist_l)

    def _vocal_stripped_variant(full_name, artist_name):
        """A qualifier-bracketed name whose base song is NOT itself
        voiceless: «Song (Karaoke Version)» is a variant of «Song»."""
        base = re.sub(r"\(.*?\)|\[.*?\]", " ",
                      str(full_name or "")).strip()
        if not base or base == full_name:
            return False
        return qualifiers.analyze(full_name, base,
                                  artist_name)["drop"]

    with _LIB_LOCK:
        lib = load_library()
        for art in lib.get("artists", []):
            albums = art.get("albums", [])
            drop = set()
            names_seen = set()
            for alb in sorted(albums,
                              key=lambda x: 0
                              if x.get("album_type") == "album" else 1):
                for trk in alb.get("tracks", []):
                    key = sanitize_name(trk.get("name") or "").lower()
                    if not key:
                        continue
                    if key in names_seen:
                        drop.add(str(trk.get("id")))
                        continue
                    names_seen.add(key)
            if drop:
                for alb in albums:
                    alb["tracks"] = [t for t in alb.get("tracks", [])
                                     if str(t.get("id")) not in drop]
                stats["tracks_deduped"] += len(drop)
                status.log.info("Дедуп дерева: у «%s» удалено %d дублей "
                                "треков", art.get("name"), len(drop))
        if stats["tracks_deduped"]:
            save_library(lib)

    if not os.path.isdir(save_folder):
        return stats

    dir_map = _map_artist_dirs(save_folder)
    conn = None
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        cur = conn.cursor()
        for a in cfg.get("artists", []):
            if not (isinstance(a, dict) and a.get("name")):
                continue
            name = str(a["name"]).strip()
            sanitized = sanitize_name(name)
            if not sanitized:
                continue
            dirs_ = [p for p in dir_map.get(sanitized.lower(), [])
                     if os.path.isdir(p)]
            if not dirs_:
                continue
            art_lib = next((x for x in lib.get("artists", [])
                            if str(x.get("name") or "").lower()
                            == name.lower()), None)
            album_of = {}
            for alb in (art_lib or {}).get("albums", []):
                for trk in alb.get("tracks", []):
                    album_of.setdefault(
                        sanitize_name(trk.get("name") or "").lower(),
                        sanitize_name(alb.get("name") or "").lower())
            canonical = _artist_root(save_folder, sanitized,
                                     a.get("genre_path") or "")
            groups = {}
            for d in dirs_:
                for root, _ds, fs in os.walk(d):
                    for f in fs:
                        if f.lower().endswith(".mp3"):
                            groups.setdefault(f.lower(),
                                              []).append(os.path.join(root, f))
            for key, paths in sorted(groups.items()):
                if len(paths) < 2:
                    continue
                keeper = None
                # groups are keyed by FILENAME, the tree by TRACK NAME —
                # strip the extension before the lookup.
                name_key = key[:-4] if key.endswith(".mp3") else key
                album = album_of.get(name_key)
                if album:
                    # Case-insensitive: the tree stores a lowercased album
                    # name, the disk keeps its real casing.
                    want_l = os.path.join(canonical, album).lower() + os.sep
                    for p in paths:
                        if os.path.dirname(p).lower() + os.sep == want_l:
                            keeper = p
                            break
                if keeper is None:
                    in_canon = [p for p in paths
                                if os.path.dirname(p) == canonical
                                or os.path.dirname(p).startswith(
                                    canonical + os.sep)]
                    pool = in_canon or paths
                    try:
                        keeper = max(pool, key=os.path.getmtime)
                    except OSError:
                        keeper = pool[0]
                for p in sorted(paths):
                    if p == keeper:
                        continue
                    try:
                        os.remove(p)
                        stats["files_deduped"] += 1
                        cur.execute("UPDATE tracks SET filepath=? "
                                    "WHERE filepath=?", (keeper, p))
                        if cur.rowcount and cur.rowcount > 0:
                            stats["db_updated"] += cur.rowcount
                        status.log.info("Дубликат файла удалён: %s "
                                        "(оставлен %s)", p, keeper)
                    except OSError as e:
                        status.log.warning("Не удалось удалить дубликат "
                                           "%s: %s", p, e)
            for d in dirs_:
                _prune_tree_upward(d, save_folder)
        conn.commit()
    except Exception as e:
        status.log.warning("Очистка дубликатов не удалась: %s", e)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    # ---- 3. Stop-list cleanup: already-downloaded tracks whose names the
    # stop lists would refuse today (the user just added «slowed» or the
    # karaoke rule came later) are deleted: the file AND the tracks.db row,
    # so a clean version may be re-downloaded later (the tree status resets
    # with the row gone).
    deleted_rows = 0
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT id, artist, track, filepath FROM tracks")
        for rid, artist, track, fpath in cur.fetchall():
            full = str(track or "")
            if not (_name_blacklisted(full)
                    or _vocal_stripped_variant(full, artist)):
                continue
            try:
                if fpath and os.path.exists(fpath):
                    os.remove(fpath)
                    _prune_tree_upward(
                        os.path.dirname(fpath), save_folder)
            except OSError as e:
                status.log.warning("Не удалось удалить файл стоп-листа "
                                   "%s: %s", fpath, e)
            cur.execute("DELETE FROM tracks WHERE id=?", (rid,))
            deleted_rows += 1
            status.log.info("Стоп-лист (уже скачан, удалён): %s — %s",
                            artist, full)
        conn.commit()
    except Exception as e:
        status.log.warning("Очистка стоп-лист-треков не удалась: %s", e)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    stats["blacklist_deleted"] = deleted_rows
    if deleted_rows:
        try:
            with _LIB_LOCK:
                lib = load_library()
                changed = False
                for art in lib.get("artists", []):
                    for alb in art.get("albums", []):
                        for trk in alb.get("tracks", []):
                            full = str(trk.get("name") or "")
                            if (_name_blacklisted(full)
                                    or _vocal_stripped_variant(
                                        full, art.get("name"))):
                                if (trk.get("downloaded")
                                        or trk.get("no_match")
                                        or trk.get("error_code")):
                                    trk["downloaded"] = False
                                    trk["no_match"] = False
                                    trk["error_code"] = ""
                                    changed = True
                if changed:
                    save_library(lib)
        except Exception:
            pass

    # ---- 4. Content audit (0.5.59) — now the general VERIFIER (0.5.63):
    # every downloaded file is verified against what the row promises
    # (readable audio, duration vs metadata, ID3 tags, stop qualifiers).
    # Files already stamped by the CURRENT verifier version are skipped
    # cheaply; a version bump re-verifies everything («если верификатор
    # обновился — перепроверяем»). A failed file is deleted with its row
    # and the tree status resets — the next scan downloads a proper
    # version, so «запись концерта» can never stay in place of the song.
    from . import verifier as ver_mod
    # 0.5.79/0.5.80: a USER-PINNED source is a deliberate choice — the
    # pinned video may legitimately differ from the Spotify metadata
    # (duration, qualifiers), so the verifier must never delete its file
    # (that would loop: scan re-downloads the pinned video, verifier
    # deletes it again). A corrupted pinned file is the user's 💥 to redo.
    try:
        pinned_ids = {str(k) for k in (cfg.get("manual_tracks") or {})}
    except Exception:
        pinned_ids = set()
    metadata_deleted = 0
    pinned_skipped = 0
    verified_ok = 0
    verified_bad = 0
    already_stamped = 0
    verified_by_code = {}
    deleted_pairs = set()
    conn = None
    try:
        conn = sqlite3.connect(db_mod.DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT id, spotify_track_id, artist, track, filepath, "
                    "duration_ms FROM tracks")
        all_rows = cur.fetchall()
        # the pin is keyed by the TREE track id — the row's spotify_track_id
        pinned_skipped = sum(1 for r in all_rows
                             if str(r[1]) in pinned_ids)
        rows = [r for r in all_rows if str(r[1]) not in pinned_ids]
        # tree «verified» marks by (artist_lower, track_lower): the cheap
        # skip without opening the file.
        tree_verified = {}
        with _LIB_LOCK:
            lib = load_library()
        for art in lib.get("artists", []):
            for alb in art.get("albums", []):
                for trk in alb.get("tracks", []):
                    if trk.get("downloaded") and \
                            (trk.get("verified") or {}).get("v") \
                            == ver_mod.VERIFIER_VERSION:
                        tree_verified[(str(art.get("name") or "").lower(),
                                       str(trk.get("name") or "").lower())] \
                            = True
        changed_pairs = set()
        for rid, _spid, artist, track, fpath, duration_ms in rows:
            pair = (str(artist or "").lower(), str(track or "").lower())
            if not fpath or not os.path.exists(fpath):
                continue          # stale rows are not this stage's business
            if tree_verified.get(pair) or \
                    ver_mod.read_stamp(fpath) == ver_mod.VERIFIER_VERSION:
                verified_ok += 1
                already_stamped += 1
                if pair not in tree_verified:
                    changed_pairs.add(pair)   # file-side stamp -> tree mark
                continue
            verdict = ver_mod.verify_file(fpath, duration_ms, track, artist)
            if not verdict["ok"]:
                try:
                    os.remove(fpath)
                    _prune_tree_upward(os.path.dirname(fpath), save_folder)
                except OSError as e:
                    status.log.warning("Не удалось удалить непрошедший "
                                       "верификацию файл %s: %s", fpath, e)
                cur.execute("DELETE FROM tracks WHERE id=?", (rid,))
                metadata_deleted += 1
                verified_bad += 1
                verified_by_code[verdict["code"]] = \
                    verified_by_code.get(verdict["code"], 0) + 1
                deleted_pairs.add(pair)
                # Лог замены с указанием причины: почему файл не считается
                # тем самым треком и что произойдёт дальше.
                status.log.info(
                    "Замена верификатором (%s): %s — %s — %s; файл удалён, "
                    "перекачается при следующем скане",
                    verdict["code"], artist, track, verdict["detail"])
            else:
                ver_mod.write_stamp(fpath)
                verified_ok += 1
                changed_pairs.add(pair)
                status.log.debug(
                    "Верификация пройдена (v%d): %s — %s (%s)",
                    ver_mod.VERIFIER_VERSION, artist, track, fpath)
        conn.commit()
        if changed_pairs or deleted_pairs:
            with _LIB_LOCK:
                lib = load_library()
                changed = False
                for art in lib.get("artists", []):
                    for alb in art.get("albums", []):
                        for trk in alb.get("tracks", []):
                            pair = (str(art.get("name") or "").lower(),
                                    str(trk.get("name") or "").lower())
                            if pair in deleted_pairs and (
                                    trk.get("downloaded")
                                    or trk.get("no_match")
                                    or trk.get("error_code")):
                                trk["downloaded"] = False
                                trk["no_match"] = False
                                trk["error_code"] = ""
                                trk.pop("verified", None)
                                changed = True
                            elif pair in changed_pairs and trk.get("downloaded") \
                                    and not trk.get("verified"):
                                trk["verified"] = {
                                    "v": ver_mod.VERIFIER_VERSION}
                                changed = True
                if changed:
                    save_library(lib)
    except Exception as e:
        status.log.warning("Верификация библиотеки не удалась: %s", e)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    stats["metadata_deleted"] = metadata_deleted
    stats["verified_ok"] = verified_ok
    stats["verified_bad"] = verified_bad
    stats["verified_by_code"] = verified_by_code
    stats["already_stamped"] = already_stamped
    stats["pinned_skipped"] = pinned_skipped
    if metadata_deleted:
        reasons = ", ".join("%s: %d" % (c, n) for c, n in
                            sorted(verified_by_code.items()))
        status.log.info("Верификация: проверено %d, пройдено %d "
                        "(из них помечены ранее %d), удалено %d [%s] — "
                        "замены перекачаются при следующем скане",
                        verified_ok + verified_bad, verified_ok,
                        already_stamped, verified_bad, reasons)
    elif already_stamped:
        status.log.info("Верификация: все %d файлов уже помечены v%d "
                        "— перепроверка не требуется",
                        already_stamped, ver_mod.VERIFIER_VERSION)
    if stats["files_deduped"] or stats["tracks_deduped"] \
            or stats["blacklist_deleted"] or stats["metadata_deleted"]:
        status.log.info("Очистка завершена: дублей треков %d, файлов %d, "
                        "записей БД %d, стоп-лист удалено %d, "
                        "не-музыкальных/чужих %d; верифицировано %d",
                        stats["tracks_deduped"], stats["files_deduped"],
                        stats["db_updated"], stats["blacklist_deleted"],
                        stats["metadata_deleted"], stats["verified_ok"])
    return stats


def check_library_files(cfg, lib=None):
    if lib is None:
        lib = load_library()
    
    save_folder = cfg.get("save_folder", "downloads")
    import shutil

    # Keep library.json artist metadata (source, ids, genre_path, followers) in
    # sync with config.json WITHOUT any network calls. This is important when the
    # user changes an artist's genre/folder or monitoring platform: the card must
    # land in the right group / show the right platform right away.
    cfg_by_name = {}
    for a in cfg.get("artists", []):
        if isinstance(a, dict) and a.get("name"):
            cfg_by_name[str(a.get("name")).lower().strip()] = a

    for art in lib.get("artists", []):
        art_name = art.get("name", "")

        cfg_a = cfg_by_name.get(str(art_name).lower().strip())
        if cfg_a:
            art["source"] = cfg_a.get("source", art.get("source", "deezer"))
            if cfg_a.get("downloader"):
                art["downloader"] = cfg_a["downloader"]
            if cfg_a.get("spotify_id"):
                art["spotify_id"] = cfg_a["spotify_id"]
            if cfg_a.get("deezer_id"):
                art["deezer_id"] = cfg_a["deezer_id"]
            if cfg_a.get("yandex_id"):
                art["yandex_id"] = cfg_a["yandex_id"]
            if cfg_a.get("zvuk_id"):
                art["zvuk_id"] = cfg_a["zvuk_id"]
            if cfg_a.get("genre_path") is not None:
                art["genre_path"] = cfg_a.get("genre_path", "")
            if art.get("id") is None:
                art["id"] = cfg_a.get("spotify_id") or cfg_a.get("deezer_id") or cfg_a.get("id") or art_name
        sanitized_art = sanitize_name(art_name)
        artist_dir = os.path.join(save_folder, sanitized_art)
        
        # Resolve genre_path from the artist
        genre_path = art.get("genre_path", "")
        if not genre_path:
            for a in cfg.get("artists", []):
                if isinstance(a, dict) and a.get("name") == art_name:
                    genre_path = a.get("genre_path", "")
                    break
                    
        # Construct active target path
        if genre_path:
            path_parts = [save_folder] + [p.strip() for p in genre_path.split("/") if p.strip()] + [sanitized_art]
            target_artist_dir = os.path.join(*path_parts)
        else:
            target_artist_dir = os.path.join(save_folder, sanitized_art)
        
        # 1. Map each normalized track name to its preferred physical album
        track_preferred_album = {}
        
        full_albums = [alb for alb in art.get("albums", []) if alb.get("album_type") == "album"]
        single_albums = [alb for alb in art.get("albums", []) if alb.get("album_type") == "single"]
        
        for alb in full_albums:
            alb_name = alb.get("name", "")
            for trk in alb.get("tracks", []):
                norm_trk_key = sanitize_name(trk.get("name", "")).lower()
                if norm_trk_key not in track_preferred_album:
                    track_preferred_album[norm_trk_key] = sanitize_name(alb_name)
                    
        for alb in single_albums:
            alb_name = alb.get("name", "")
            for trk in alb.get("tracks", []):
                norm_trk_key = sanitize_name(trk.get("name", "")).lower()
                if norm_trk_key not in track_preferred_album:
                    track_preferred_album[norm_trk_key] = sanitize_name(alb_name)
                    
        # 2. Build a lookup map of existing files currently on disk for this artist
        disk_files = {} # maps normalized_track_name.lower() -> physical_path
        
        # Check general save folder
        if os.path.exists(save_folder):
            for f in os.listdir(save_folder):
                if f.lower().endswith(".mp3") and f.lower().startswith(sanitized_art.lower() + " - "):
                    prefix_len = len(sanitized_art) + 3
                    t_name = f[prefix_len:-4]
                    disk_files[sanitize_name(t_name).lower()] = os.path.join(save_folder, f)
                    
        # Check old artist subfolder
        if os.path.exists(artist_dir):
            for root, dirs, files in os.walk(artist_dir):
                for f in files:
                    if f.lower().endswith(".mp3"):
                        t_name = f[:-4]
                        if t_name.lower().startswith(sanitized_art.lower() + " - "):
                            t_name = t_name[len(sanitized_art) + 3:]
                        disk_files[sanitize_name(t_name).lower()] = os.path.join(root, f)
                        
        # Check new nested target artist subfolder
        if target_artist_dir != artist_dir and os.path.exists(target_artist_dir):
            for root, dirs, files in os.walk(target_artist_dir):
                for f in files:
                    if f.lower().endswith(".mp3"):
                        t_name = f[:-4]
                        if t_name.lower().startswith(sanitized_art.lower() + " - "):
                            t_name = t_name[len(sanitized_art) + 3:]
                        disk_files[sanitize_name(t_name).lower()] = os.path.join(root, f)
                        
        # 3. For each track in each album/single:
        # Check if it exists anywhere on disk.
        # If yes, downloaded = True. If it is not in its preferred folder, MOVE it!
        # If no, downloaded = False.
        for alb in art.get("albums", []):
            alb_name = alb.get("name", "")
            
            for trk in alb.get("tracks", []):
                trk_name = trk.get("name", "")
                trk_id = trk.get("id")
                sanitized_trk = sanitize_name(trk_name)
                norm_key = sanitized_trk.lower()
                
                if norm_key in disk_files:
                    trk["downloaded"] = True
                    current_path = disk_files[norm_key]
                    
                    pref_alb_name = track_preferred_album.get(norm_key, sanitize_name(alb_name))
                    target_path = os.path.join(target_artist_dir, pref_alb_name, sanitized_trk + ".mp3")
                    
                    if os.path.exists(current_path) and os.path.abspath(current_path) != os.path.abspath(target_path):
                        try:
                            # Make source path absolute for reliable comparison
                            src_abs = os.path.abspath(current_path)
                            dst_abs = os.path.abspath(target_path)
                            if os.path.exists(src_abs) and src_abs != dst_abs:
                                os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
                                shutil.move(src_abs, dst_abs)
                                if not os.path.exists(dst_abs):
                                    _log.error("Migration failed: %s -> %s (file not at destination)", src_abs, dst_abs)
                                else:
                                    status.log.info("Авто-сортировка: перенесён трек '%s' из '%s' в приоритетный альбом '%s'",
                                                trk_name, os.path.basename(os.path.dirname(src_abs)), pref_alb_name)
                                    disk_files[norm_key] = dst_abs
                                    # Clean up old folder if empty
                                    old_dir = os.path.dirname(src_abs)
                                    if os.path.exists(old_dir) and os.path.abspath(old_dir) != os.path.abspath(artist_dir) and os.path.abspath(old_dir) != os.path.abspath(target_artist_dir):
                                        try:
                                            remaining = [x for x in os.listdir(old_dir) if not x.startswith('.')]
                                            if not remaining:
                                                os.rmdir(old_dir)
                                                status.log.info("Удалена опустевшая папка сингла/дубликата: '%s'", os.path.basename(old_dir))
                                        except Exception:
                                            pass
                        except Exception as me:
                            _log.warning("Failed to auto-migrate old file %s -> %s: %s", current_path, target_path, me)
                else:
                    trk["downloaded"] = False
                    
    save_library(lib)
    return lib


def update_library_metadata(cfg, only_name=None):
    # NOTE: not @_serialized on purpose. This function spends minutes in
    # network I/O (album + track fetching); holding the global update lock
    # the whole time blocked scan's sync_artist_to_library, which stalled
    # the whole scan ("перестал мониторить на альбомы"). The lock is taken
    # only around the final write phase, and the library is re-read there
    # so nothing fetched concurrently by the scan is clobbered.
    lib = load_library()
    
    # Store existing ignored, no_match, and error_code status to preserve them
    ignored_artists = {}
    ignored_albums = {}
    ignored_tracks = {}
    no_match_tracks = {}
    error_code_tracks = {}
    
    for art in lib.get("artists", []):
        art_id = str(art.get("id") or art.get("name")).strip()
        ignored_artists[art_id] = art.get("ignored", False)
        for alb in art.get("albums", []):
            alb_id = str(alb.get("id")).strip()
            ignored_albums[alb_id] = alb.get("ignored", False)
            for trk in alb.get("tracks", []):
                trk_id = str(trk.get("id")).strip()
                ignored_tracks[trk_id] = trk.get("ignored", False)
                no_match_tracks[trk_id] = trk.get("no_match", False)
                error_code_tracks[trk_id] = trk.get("error_code")
                
    # Pre-build clients for efficiency
    proxy = (cfg.get("proxy") or "").strip() or None
    deezer_src = src_mod.DeezerSource(proxy=proxy)
    spotify_src = None
    cid = (cfg.get("spotify_client_id") or "").strip()
    csec = (cfg.get("spotify_client_secret") or "").strip()
    if cid and csec:
        try:
            import core.spotify as sp_mod
            spotify_src = sp_mod.SpotifyClient(cid, csec, proxy=proxy)
        except Exception as e:
            _log.warning("Failed to initialize Spotify client for metadata update: %s", e)
            
    fallback_src = src_mod.MultiFallbackSource(cfg)
    
    new_artists = []
    resolved_artists_for_config = []
    only = (only_name or "").strip().lower()
    
    for artist_entry in cfg.get("artists", []):
        if isinstance(artist_entry, dict):
            entry_id = artist_entry.get("id")
            entry_name = artist_entry.get("name", "")
            spotify_name = artist_entry.get("spotify_name")
            entry_source = cfg_mod.artist_source_for_entry(artist_entry, cfg)
            # The resolved source drives the lookups below, but the config
            # write-back keeps the user's raw choice: "auto" must keep
            # following the global music_source, not freeze into a platform.
            raw_source = artist_entry.get("source", "auto")
            saved_spotify_id = artist_entry.get("spotify_id")
            saved_deezer_id = artist_entry.get("deezer_id")
            saved_yandex_id = artist_entry.get("yandex_id")
            saved_zvuk_id = artist_entry.get("zvuk_id")
        else:
            entry_id = None
            entry_name = str(artist_entry)
            spotify_name = None
            entry_source = cfg_mod.artist_source_for_entry(None, cfg)
            raw_source = "auto"
            saved_spotify_id = None
            saved_deezer_id = None
            saved_yandex_id = None
            saved_zvuk_id = None

        if only:
            names = {str(entry_name or "").strip().lower()}
            if spotify_name:
                names.add(str(spotify_name).strip().lower())
            if only not in names:
                continue
            
        # Parse entry_name to see if it is a link or raw ID
        parsed_kind, parsed_val = src_mod.parse_input(entry_name)
        if parsed_kind == "spotify_id":
            saved_spotify_id = parsed_val
            resolved_name = None
            if spotify_src:
                try:
                    sa = spotify_src.get_artist(parsed_val)
                    resolved_name = sa.get("name")
                except Exception:
                    pass
            if not resolved_name:
                try:
                    resolved_name = src_mod.resolve_spotify_name(parsed_val)
                except Exception:
                    pass
            if resolved_name:
                entry_name = resolved_name
        elif parsed_kind == "deezer_id":
            saved_deezer_id = parsed_val
            try:
                da = deezer_src.get_artist(parsed_val)
                entry_name = da.get("name", entry_name)
            except Exception:
                pass

        # Resolve missing Spotify ID (exact name first, then closest)
        if not saved_spotify_id and spotify_src:
            try:
                saved_spotify_id = _match_spotify_id(spotify_src, entry_name)
            except Exception as e:
                _log.warning("Spotify search failed for %s: %s", entry_name, e)
                
        # Resolve missing Deezer ID
        if not saved_deezer_id:
            try:
                da_list = deezer_src.search_artists(entry_name, limit=1)
                if da_list:
                    saved_deezer_id = da_list[0]["id"]
            except Exception:
                pass

        # Resolve missing Zvuk ID (used when the artist is monitored via Zvuk).
        if not saved_zvuk_id:
            try:
                from . import zvuk as zv_mod
                zvs = zv_mod.ZvukSource(token=(cfg.get("zvuk_token") or "").strip() or None, proxy=proxy)
                zhits = zvs.search_artists(entry_name, limit=5)
                if zhits:
                    saved_zvuk_id = zhits[0].get("id")
            except Exception:
                pass

        # Select which active source client to use
        active_id = None
        active_src = fallback_src
        fallback_deezer = False
        fallback_reason = ""
        # Honor the artist's chosen monitoring platform when fetching albums.
        try:
            active_src.priority = entry_source
        except Exception:
            pass
        
        active_src = fallback_src
        if saved_spotify_id and entry_source != "zvuk":
            active_id = saved_spotify_id
        elif saved_zvuk_id:
            active_id = saved_zvuk_id
            fallback_deezer = True
            fallback_reason = "no_spotify_id"
        elif saved_deezer_id:
            active_id = saved_deezer_id
            fallback_deezer = True
            fallback_reason = "no_spotify_id"
        else:
            active_id = entry_name
            fallback_deezer = True
            fallback_reason = "no_spotify_id"

        # Get followers
        followers = 0
        if spotify_src and saved_spotify_id:
            try:
                sa = spotify_src.get_artist(saved_spotify_id)
                followers = sa.get("followers", 0) or 0
            except Exception:
                pass
        if not saved_spotify_id and not followers and saved_deezer_id:
            try:
                da = deezer_src.get_artist(saved_deezer_id)
                followers = da.get("followers", 0)
            except Exception:
                pass

        spot_artist = spotify_name or entry_name
        from . import catalog as cat_mod
        if not cat_mod.is_real_artist_name(spot_artist, saved_spotify_id):
            resolved = cat_mod.resolve_public_artist_name(saved_spotify_id) if saved_spotify_id else None
            if resolved:
                spot_artist = resolved
                entry_name = resolved
        if not followers:
            try:
                from . import yandex as ya_mod
                ya = ya_mod.YandexSource(token=(cfg.get("yandex_token") or "").strip() or None)
                ya_hits = ya.search_artists(spot_artist, limit=1)
                if ya_hits:
                    followers = ya_hits[0].get("followers", 0) or 0
            except Exception:
                pass
        if not saved_yandex_id:
            try:
                from . import yandex as ya_mod
                ya = ya_mod.YandexSource(token=(cfg.get("yandex_token") or "").strip() or None)
                ya_hits = ya.search_artists(spot_artist, limit=5)
                if ya_hits:
                    saved_yandex_id = ya_hits[0].get("id")
            except Exception:
                pass
        status.status["current_stage"] = f"Сеть: разрешение артиста {spot_artist}..."

        albums = []
        max_albums = cfg.get("max_albums_per_artist", 99999)

        def _usable(cands):
            good = []
            for a in cands or []:
                nm = str(a.get("name") or "").strip()
                aid = str(a.get("id") or "")
                if not nm or nm == aid:
                    continue
                if len(nm) == 22 and nm.isalnum() and not nm.isdigit():
                    continue
                good.append(a)
            if cands and len(good) * 2 < len(cands):
                return []
            return good

        if saved_spotify_id and spotify_src and not saved_yandex_id:
            try:
                albums = _usable(spotify_src.get_albums(saved_spotify_id, limit=max_albums))
            except Exception as e:
                _log.warning("Spotify albums failed for %s: %s", spot_artist, e)
                albums = []
        if len(albums) < 8:
            try:
                cat_id = saved_yandex_id or active_id
                albums = _usable(active_src.get_albums(cat_id, limit=max_albums, artist_name=spot_artist)) or albums
                if albums and any(str(a.get("id") or "").startswith("ya-") for a in albums):
                    fallback_deezer = False
                    fallback_reason = "yandex"
            except Exception as e:
                _log.warning("Failed to fetch albums for %s: %s", spot_artist, e)
            
        artist_node = {
            "id": (saved_spotify_id or saved_zvuk_id or saved_deezer_id or spot_artist),
            "name": spot_artist,
            "source": entry_source,
            "downloader": (artist_entry.get("downloader") or "") if isinstance(artist_entry, dict) else "",
            "spotify_id": saved_spotify_id,
            "deezer_id": saved_deezer_id,
            "yandex_id": saved_yandex_id,
            "zvuk_id": saved_zvuk_id,
            "followers": followers,
            "fallback_deezer": fallback_deezer,
            "fallback_reason": fallback_reason,
            "genre_path": artist_entry.get("genre_path", "") if isinstance(artist_entry, dict) else "",
            "ignored": ignored_artists.get(str(saved_spotify_id or saved_zvuk_id or saved_deezer_id or spot_artist).strip(), False),
            "albums": []
        }
        
        if albums:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            album_nodes_map = {}
            
            def fetch_album_tracks_task(alb):
                alb_id = alb["id"]
                alb_name = alb["name"]
                try:
                    tracks_data = []
                    if saved_spotify_id and spotify_src and len(str(alb_id)) == 22:
                        try:
                            tracks_data = spotify_src.get_album_tracks(alb_id)
                        except Exception:
                            tracks_data = []
                    if not tracks_data and str(alb_id).startswith("ya-"):
                        try:
                            from . import yandex as ya_mod
                            ya = ya_mod.YandexSource(token=(cfg.get("yandex_token") or "").strip() or None)
                            tracks_data = ya.get_album_tracks(alb_id)
                        except Exception:
                            tracks_data = []
                    if not tracks_data and str(alb_id).startswith("zvuk-"):
                        try:
                            from . import zvuk as zv_mod
                            zv = zv_mod.ZvukSource(token=(cfg.get("zvuk_token") or "").strip() or None, proxy=proxy)
                            tracks_data = zv.get_album_tracks(alb_id)
                        except Exception:
                            tracks_data = []
                    if not tracks_data:
                        tracks_data = active_src.get_album_tracks(
                            alb_id, album_name=alb_name, artist_name=spot_artist
                        )
                except Exception as e:
                    _log.debug("Failed to get tracks for album %s: %s", alb_name, e)
                    tracks_data = []
                return alb_id, alb_name, tracks_data

            status.status["current_stage"] = f"Сеть: {spot_artist} — подготовка сбора..."
            
            with ThreadPoolExecutor(max_workers=6) as executor:
                futures = {executor.submit(fetch_album_tracks_task, alb): alb for alb in albums}
                completed = 0
                for fut in as_completed(futures):
                    completed += 1
                    try:
                        alb_id, alb_name, tracks_data = fut.result()
                        status.status["current_stage"] = f"Сеть: {spot_artist} — сбор ({completed}/{len(albums)} альбомов)..."
                        
                        album_node = {
                            "id": alb_id,
                            "name": alb_name,
                            "album_type": next((a.get("album_type", "album") for a in albums if a["id"] == alb_id), "album"),
                            "ignored": ignored_albums.get(str(alb_id).strip(), False),
                            "tracks": []
                        }
                        
                        seen_tracks = set()
                        for trk in tracks_data:
                            trk_id = trk["id"]
                            if trk_id in seen_tracks:
                                continue
                            seen_tracks.add(trk_id)
                            
                            track_node = {
                                "id": trk_id,
                                "name": trk["name"],
                                "duration_ms": trk.get("duration_ms", 0),
                                "ignored": ignored_tracks.get(str(trk_id).strip(), False),
                                "no_match": no_match_tracks.get(str(trk_id).strip(), False),
                                "error_code": error_code_tracks.get(str(trk_id).strip()),
                                "downloaded": False
                            }
                            album_node["tracks"].append(track_node)
                            
                        album_nodes_map[alb_id] = album_node
                    except Exception as e:
                        _log.debug("Failed to fetch tracks in parallel: %s", e)
                        
            # Append them in the original sorted album order
            for alb in albums:
                if alb["id"] in album_nodes_map:
                    artist_node["albums"].append(album_nodes_map[alb["id"]])
                    
        new_artists.append(artist_node)
        
        resolved_artists_for_config.append({
            "id": saved_spotify_id or saved_zvuk_id or saved_deezer_id or spot_artist,
            "name": spot_artist,
            "source": raw_source,
            "downloader": (artist_entry.get("downloader") or "") if isinstance(artist_entry, dict) else "",
            "spotify_name": spot_artist if saved_spotify_id else None,
            "spotify_id": saved_spotify_id,
            "deezer_id": saved_deezer_id,
            "yandex_id": saved_yandex_id,
            "zvuk_id": saved_zvuk_id,
            "youtube_channels": (artist_entry.get("youtube_channels") or []) if isinstance(artist_entry, dict) else [],
            "genre_path": artist_entry.get("genre_path", "") if isinstance(artist_entry, dict) else "",
        })

    if only and not new_artists:
        status.status["current_stage"] = "✅ Завершено"
        return lib

    # --- write phase (short, under both locks) ------------------------------
    # Re-read library.json under _LIB_LOCK: the network phase above ran
    # lock-free and the scan may have synced artists meanwhile — the
    # load→merge→save sequence must be atomic against sync_artist_to_library
    # or a scan's sync could be lost.
    with _UPDATE_LOCK, _LIB_LOCK:
        lib = load_library()
        by_name = {}
        for node in new_artists:
            by_name[str(node.get("name") or "").strip().lower()] = node
        merged = []
        seen = set()
        for art in lib.get("artists", []):
            nm = str(art.get("name") or "").strip().lower()
            if nm in by_name:
                merged.append(by_name[nm])
                seen.add(nm)
            else:
                merged.append(art)
        for nm, node in by_name.items():
            if nm not in seen:
                merged.append(node)
        if not only:
            # A full refresh mirrors the monitored set: artists removed from
            # the config leave the library too (the old wholesale replace did
            # this implicitly).
            merged = [art for art in merged
                      if str(art.get("name") or "").strip().lower() in by_name]
        lib["artists"] = merged
        save_library(lib)

        resolved_by_name = {}
        for ra in resolved_artists_for_config:
            resolved_by_name[str(ra.get("name") or "").strip().lower()] = ra
        for i, a in enumerate(cfg.get("artists", [])):
            if not isinstance(a, dict):
                continue
            ra = resolved_by_name.get(str(a.get("name") or "").strip().lower())
            if ra:
                cfg["artists"][i].update(ra)
        cfg_mod.save_config(cfg)

    status.status["current_stage"] = "Сеть: локальная сверка файлов..."
    check_library_files(cfg, lib)

    # Restore idle/completed state
    status.status["current_stage"] = "✅ Завершено"
    return lib


@_serialized
def sync_artist_to_library(spot_artist, artist_id, albums, src, cfg):
    with _LIB_LOCK:
        lib = load_library()
        
        ignored_artists = {}
        ignored_albums = {}
        ignored_tracks = {}
        no_match_tracks = {}
        error_code_tracks = {}
        
        for art in lib.get("artists", []):
            art_id = str(art.get("id") or art.get("name")).strip()
            ignored_artists[art_id] = art.get("ignored", False)
            for alb in art.get("albums", []):
                alb_id = str(alb.get("id")).strip()
                ignored_albums[alb_id] = alb.get("ignored", False)
                for trk in alb.get("tracks", []):
                    trk_id = str(trk.get("id")).strip()
                    ignored_tracks[trk_id] = trk.get("ignored", False)
                    no_match_tracks[trk_id] = trk.get("no_match", False)
                    error_code_tracks[trk_id] = trk.get("error_code")
                    
        # Safely determine spotify_id and deezer_id
        spotify_id = None
        deezer_id = None
        zvuk_id = None
        yandex_id = None
        if isinstance(artist_id, str):
            if artist_id.isdigit():
                deezer_id = artist_id
            elif len(artist_id) == 22:
                spotify_id = artist_id
                
        # Find if this artist already has saved IDs in config
        entry_source = cfg_mod.artist_source_for_entry(None, cfg)
        downloader = ""
        genre_path = ""
        for a in cfg.get("artists", []):
            if isinstance(a, dict) and a.get("name") == spot_artist:
                if not spotify_id:
                    spotify_id = a.get("spotify_id")
                if not deezer_id:
                    deezer_id = a.get("deezer_id")
                if not zvuk_id:
                    zvuk_id = a.get("zvuk_id")
                if not yandex_id:
                    yandex_id = a.get("yandex_id")
                entry_source = cfg_mod.artist_source_for_entry(a, cfg)
                downloader = a.get("downloader") or ""
                genre_path = a.get("genre_path", "")
                
        # A pure numeric artist_id could be a Zvuk id (source == zvuk).
        if entry_source == "zvuk" and artist_id and str(artist_id).isdigit():
            zvuk_id = zvuk_id or str(artist_id)
                
        artist_node = {
            "id": (spotify_id or zvuk_id or deezer_id or artist_id or spot_artist),
            "name": spot_artist,
            "source": entry_source,
            "downloader": downloader,
            "spotify_id": spotify_id,
            "deezer_id": deezer_id,
            "yandex_id": yandex_id,
            "zvuk_id": zvuk_id,
            "genre_path": genre_path,
            "ignored": ignored_artists.get(str(artist_id or spot_artist).strip(), False),
            "albums": []
        }
        
        from concurrent.futures import ThreadPoolExecutor, as_completed
        album_nodes_map = {}
        
        def fetch_task(alb):
            alb_id = alb["id"]
            alb_name = alb["name"]
            try:
                tracks_data = src.get_album_tracks(alb_id)
            except Exception:
                tracks_data = []
            return alb_id, alb_name, tracks_data
            
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {executor.submit(fetch_task, alb): alb for alb in albums}
            for fut in as_completed(futures):
                try:
                    alb_id, alb_name, tracks_data = fut.result()
                    album_node = {
                        "id": alb_id,
                        "name": alb_name,
                        "album_type": next((a.get("album_type", "album") for a in albums if a["id"] == alb_id), "album"),
                        "ignored": ignored_albums.get(str(alb_id).strip(), False),
                        "tracks": []
                    }
                    seen_tracks = set()
                    for trk in tracks_data:
                        trk_id = trk["id"]
                        if trk_id in seen_tracks:
                            continue
                        seen_tracks.add(trk_id)
                        
                        track_node = {
                            "id": trk_id,
                            "name": trk["name"],
                            "duration_ms": trk.get("duration_ms", 0),
                            "ignored": ignored_tracks.get(str(trk_id).strip(), False),
                            "no_match": no_match_tracks.get(str(trk_id).strip(), False),
                            "error_code": error_code_tracks.get(str(trk_id).strip()),
                            "downloaded": False
                        }
                        album_node["tracks"].append(track_node)
                    album_nodes_map[alb_id] = album_node
                except Exception:
                    pass
                    
        for alb in albums:
            if alb["id"] in album_nodes_map:
                artist_node["albums"].append(album_nodes_map[alb["id"]])

        # One artist — one track per name: releases like «Wretched and
        # Divine» / «…: Ultimate Edition» (or an album + its single) list
        # the SAME songs under different ids. Full albums win over singles,
        # otherwise the source order decides; duplicates are dropped so the
        # tree and the downloads stay consistent.
        drop_ids = set()
        names_seen = set()
        for alb in sorted(albums,
                          key=lambda x: 0 if x.get("album_type") == "album"
                          else 1):
            node = album_nodes_map.get(alb["id"])
            if not node:
                continue
            for trk in node.get("tracks", []):
                key = sanitize_name(trk.get("name") or "").lower()
                if not key:
                    continue
                if key in names_seen:
                    drop_ids.add(str(trk.get("id")))
                    continue
                names_seen.add(key)
        if drop_ids:
            for node in artist_node["albums"]:
                node["tracks"] = [t for t in node.get("tracks", [])
                                  if str(t.get("id")) not in drop_ids]
                
        new_artists = []
        replaced = False
        for art in lib.get("artists", []):
            if str(art.get("name", "")).lower().strip() == str(spot_artist).lower().strip():
                new_artists.append(artist_node)
                replaced = True
            else:
                new_artists.append(art)
        if not replaced:
            new_artists.append(artist_node)
            
        lib["artists"] = new_artists
        check_library_files(cfg, lib)


def is_track_ignored(artist_name, album_name, track_id, lib=None):
    if lib is None:
        lib = load_library()
    for art in lib.get("artists", []):
        if art.get("name") == artist_name:
            if art.get("ignored", False):
                return True
            for alb in art.get("albums", []):
                if alb.get("name") == album_name:
                    if alb.get("ignored", False):
                        return True
                    for trk in alb.get("tracks", []):
                        if trk.get("id") == track_id:
                            if trk.get("error_code") == "ERR-3":
                                return True
                            return trk.get("ignored", False)
    return False


def reset_filter_errors():
    with _LIB_LOCK:
        lib = load_library()
        updated = False
        for art in lib.get("artists", []):
            for alb in art.get("albums", []):
                for trk in alb.get("tracks", []):
                    if trk.get("error_code") == "ERR-3":
                        trk["error_code"] = ""
                        trk["no_match"] = False
                        updated = True
        if updated:
            save_library(lib)
        return lib


def toggle_ignore(artist_id, album_id=None, track_id=None):
    lib = load_library()
    for art in lib.get("artists", []):
        if str(art.get("id")).strip() == str(artist_id).strip() or str(art.get("name")).strip() == str(artist_id).strip():
            if album_id is None:
                new_val = not art.get("ignored", False)
                art["ignored"] = new_val
                for alb in art.get("albums", []):
                    alb["ignored"] = new_val
                    for trk in alb.get("tracks", []):
                        trk["ignored"] = new_val
                save_library(lib)
                return lib
            
            for alb in art.get("albums", []):
                if str(alb.get("id")).strip() == str(album_id).strip():
                    if track_id is None:
                        new_val = not alb.get("ignored", False)
                        alb["ignored"] = new_val
                        for trk in alb.get("tracks", []):
                            trk["ignored"] = new_val
                        
                        if not new_val:
                            art["ignored"] = False
                        else:
                            if all(al.get("ignored", False) for al in art.get("albums", [])):
                                art["ignored"] = True
                        save_library(lib)
                        return lib
                    
                    for trk in alb.get("tracks", []):
                        if str(trk.get("id")).strip() == str(track_id).strip():
                            new_val = not trk.get("ignored", False)
                            trk["ignored"] = new_val
                            
                            if not new_val:
                                alb["ignored"] = False
                                art["ignored"] = False
                            else:
                                if all(t.get("ignored", False) for t in alb.get("tracks", [])):
                                    alb["ignored"] = True
                                if all(al.get("ignored", False) for al in art.get("albums", [])):
                                    art["ignored"] = True
                            save_library(lib)
                            return lib
    return lib


def collect_download_tasks(artist_id=None, album_id=None, track_id=None, lib=None):
    """Build a flat list of track download tasks for force-downloading.

    `track_id` could be a track, in which case only that track is selected.
    `album_id` selects all tracks in one album; `artist_id` selects the whole
    artist (only tracks not already on disk). Returns list of dicts:
      {artist, album, track_name, track_id, duration_ms}
    """
    if lib is None:
        lib = load_library()
    tasks = []
    for art in lib.get("artists", []):
        art_id = str(art.get("id") or art.get("name") or "")
        art_name = art.get("name") or ""
        if artist_id and art_id != str(artist_id) and art_name != str(artist_id):
            continue
        for alb in art.get("albums", []):
            alb_id = str(alb.get("id") or "")
            if album_id and alb_id != str(album_id):
                continue
            for trk in alb.get("tracks", []):
                tid = str(trk.get("id") or "")
                if track_id and tid != str(track_id):
                    continue
                # When a single track is explicitly targeted, force it even if
                # marked downloaded (e.g. to re-download a corrupted/missing file).
                if not track_id and trk.get("downloaded"):
                    continue
                tasks.append({
                    "artist": art_name,
                    "album": alb.get("name") or "",
                    "track_name": trk.get("name") or "",
                    "track_id": tid,
                    "duration_ms": trk.get("duration_ms") or 0,
                })
    return tasks
