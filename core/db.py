import sqlite3
import os
import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "tracks.db")


def init():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist TEXT,
            track TEXT,
            spotify_track_id TEXT UNIQUE,
            youtube_id TEXT,
            filepath TEXT,
            duration_ms INTEGER,
            downloaded_at TEXT
        )
    """)
    conn.commit()
    conn.close()


def is_downloaded(spotify_track_id):
    """A track counts as downloaded only while its file is really on disk.

    «Удалил файлы — хочу перекачать заново»: a stale row (the file deleted
    by hand, a moved drive, a changed save_folder) must not block the track
    forever. Only the newest row for the id is trusted — the same one
    get_row_by_spotify_id and the replacement UPDATE flow use."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT filepath FROM tracks WHERE spotify_track_id=? "
        "ORDER BY id DESC LIMIT 1",
        (str(spotify_track_id or ""),),
    )
    row = c.fetchone()
    conn.close()
    if not row or not row[0]:
        return False
    try:
        return os.path.exists(row[0])
    except OSError:
        return False


def get_row_by_spotify_id(spotify_track_id):
    """The newest row for a track id (artist/track/youtube_id/filepath)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(
        "SELECT artist, track, youtube_id, filepath FROM tracks "
        "WHERE spotify_track_id=? ORDER BY id DESC LIMIT 1",
        (str(spotify_track_id or ""),),
    )
    r = c.fetchone()
    conn.close()
    return dict(r) if r else None


def add_track(artist, track, spotify_id, youtube_id, filepath, duration_ms):
    """Record a download; an existing row for the same track id is UPDATED
    (a replaced download must not leave two rows / a stale link)."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "UPDATE tracks SET artist=?, track=?, youtube_id=?, filepath=?, "
        "duration_ms=?, downloaded_at=? WHERE spotify_track_id=?",
        (artist, track, youtube_id, filepath, duration_ms,
         datetime.datetime.now().isoformat(), spotify_id),
    )
    if c.rowcount == 0:
        c.execute(
            "INSERT INTO tracks "
            "(artist, track, spotify_track_id, youtube_id, filepath, duration_ms, downloaded_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (artist, track, spotify_id, youtube_id, filepath, duration_ms,
             datetime.datetime.now().isoformat()),
        )
    conn.commit()
    conn.close()


def get_all_tracks(limit=1000):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(
        "SELECT artist, track, youtube_id, filepath, duration_ms, downloaded_at "
        "FROM tracks ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows

