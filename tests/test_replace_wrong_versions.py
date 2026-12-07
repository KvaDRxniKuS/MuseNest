"""«Старые файлы, загруженные в обход настроек» заменяются нормальными.

A file downloaded before the qualifier/zone rules existed (or with broken
settings) may be the wrong VERSION — a karaoke or live upload where the
studio one belongs. The scan now validates downloaded tracks against the
current pairing (cached video-title fetch), re-downloads the mismatches and
removes the replaced files; correct versions and zvuk downloads stay alone.
"""
import os
import shutil
import sys
import unittest
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor as mon  # noqa: E402
from core import db as db_mod  # noqa: E402
from core import youtube as yt_mod  # noqa: E402
from core import tags as tags_mod  # noqa: E402

TRACK_STUDIO_OK = "Три дня дождя — Привычка"
TRACK_KARAOKE = "Привычка (Karaoke Version)"
TRACK_LIVE = "Три дня дождя — Привычка (Live)"


class DbHelpers(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()

    def tearDown(self):
        db_mod.DB_PATH = self._db

    def test_add_track_updates_the_row_on_replacement(self):
        db_mod.add_track("Три дня дождя", "Привычка", "sp-1",
                         "old000000X", "/old/path.mp3", 180000)

        db_mod.add_track("Три дня дождя", "Привычка", "sp-1",
                         "new000000Y", "/new/path.mp3", 180000)

        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertEqual(row["youtube_id"], "new000000Y",
                         "a replaced download must UPDATE the row, "
                         "not leave two rows with different links")
        self.assertEqual(row["filepath"], "/new/path.mp3")
        import sqlite3
        conn = sqlite3.connect(db_mod.DB_PATH)
        n = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        conn.close()
        self.assertEqual(n, 1, "exactly one row per track id")

    def test_get_row_by_spotify_id_missing_is_none(self):
        self.assertIsNone(db_mod.get_row_by_spotify_id("nope"))


class VideoTitle(unittest.TestCase):

    def setUp(self):
        self._saved_ydl = yt_mod.yt_dlp.YoutubeDL
        self.dir = tempfile.mkdtemp()
        yt_mod.clear_video_title_cache()

    def tearDown(self):
        yt_mod.yt_dlp.YoutubeDL = self._saved_ydl
        yt_mod.clear_video_title_cache()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_title_is_fetched_flat_and_cached(self):
        extracts = []

        class _FakeYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                extracts.append(url)
                return {"title": TRACK_LIVE}

        yt_mod.yt_dlp.YoutubeDL = _FakeYdl

        self.assertEqual(yt_mod.fetch_video_title("abc00000001", {}), TRACK_LIVE)
        self.assertEqual(yt_mod.fetch_video_title("abc00000001", {}), TRACK_LIVE)
        self.assertEqual(len(extracts), 1,
                         "the second call must come from the cache")
        self.assertTrue(extracts[0].startswith("https://www.youtube.com/watch"))

    def test_a_failure_is_cached_briefly_not_forever(self):
        class _DeadYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                raise RuntimeError("no network")

        yt_mod.yt_dlp.YoutubeDL = _DeadYdl

        self.assertIsNone(yt_mod.fetch_video_title("abc00000002", {}))
        self.assertIsNone(yt_mod.fetch_video_title("abc00000002", {}),
                          "the failure is cached for the retry window")

    def test_tags_helpers_gate_youtube_ids(self):
        self.assertTrue(tags_mod.is_youtube_id("dQw4w9WgXcQ"))
        self.assertFalse(tags_mod.is_youtube_id("3862635281"),
                         "a zvuk numeric id is not a YT id")
        self.assertFalse(tags_mod.is_youtube_id("zvuk-3862635281"))
        self.assertEqual(tags_mod.source_from_row(
            {"youtube_id": "dQw4w9WgXcQ"}),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIsNone(tags_mod.source_from_row(
            {"youtube_id": "3862635281"}))


class ValidateDownloaded(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self._saved_ydl = yt_mod.yt_dlp.YoutubeDL
        self._titles = {}

        class _FakeYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                vid = url.rsplit("=", 1)[-1]
                t = ValidateDownloaded._titles.get(vid)
                if t is None:
                    raise RuntimeError("gone")
                return {"title": t}

        yt_mod.yt_dlp.YoutubeDL = _FakeYdl
        yt_mod.clear_video_title_cache()

    def tearDown(self):
        yt_mod.yt_dlp.YoutubeDL = self._saved_ydl
        yt_mod.clear_video_title_cache()
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _track(self, name, album):
        return {"id": "sp-" + name, "name": name, "album_name": album}

    def test_a_karaoke_file_is_queued_for_replacement(self):
        ValidateDownloaded._titles = {"karaoke0001": TRACK_KARAOKE}
        old = os.path.join(self.dir, "old.mp3")
        with open(old, "wb") as f:
            f.write(b"mp3")
        db_mod.add_track("Три дня дождя", "Привычка", "sp-Привычка",
                         "karaoke0001", old, 180000)

        out = mon._validate_downloaded(
            "Три дня дождя", [self._track("Привычка", "Альбом")],
            {"save_folder": self.dir})

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][1], old,
                         "the old file path travels with the replacement")

    def test_a_live_file_replaces_only_when_the_track_is_studio(self):
        ValidateDownloaded._titles = {"live0000001": TRACK_LIVE}
        old = os.path.join(self.dir, "old.mp3")
        with open(old, "wb") as f:
            f.write(b"mp3")
        db_mod.add_track("Три дня дождя", "Привычка", "sp-Привычка",
                         "live0000001", old, 180000)

        out = mon._validate_downloaded(
            "Три дня дождя", [self._track("Привычка", "Альбом")],
            {"save_folder": self.dir})

        self.assertEqual(len(out), 1, "studio track + live file = replace")

    def test_a_live_file_stays_when_the_track_is_live(self):
        ValidateDownloaded._titles = {"live0000001": TRACK_LIVE}
        db_mod.add_track("Три дня дождя", "Привычка (Live)", "sp-Привычка-L",
                         "live0000001", "/old.mp3", 180000)

        out = mon._validate_downloaded(
            "Три дня дождя",
            [self._track("Привычка (Live)", "Концерт")],
            {"save_folder": self.dir})

        self.assertEqual(out, [], "акустик — акустик: live stays with live")

    def test_a_matching_studio_file_is_left_alone(self):
        ValidateDownloaded._titles = {"studio00001": TRACK_STUDIO_OK}
        db_mod.add_track("Три дня дождя", "Привычка", "sp-Привычка",
                         "studio00001", "/old.mp3", 180000)

        out = mon._validate_downloaded(
            "Три дня дождя", [self._track("Привычка", "Альбом")],
            {"save_folder": self.dir})

        self.assertEqual(out, [])

    def test_zvuk_rows_and_missing_rows_are_not_touched(self):
        db_mod.add_track("Три дня дождя", "Комета", "sp-Комета",
                         "3862635281", "/zvuk.mp3", 180000)

        out = mon._validate_downloaded(
            "Три дня дождя", [self._track("Комета", "Альбом")],
            {"save_folder": self.dir})

        self.assertEqual(out, [],
                         "zvuk downloads have no YT link — never replaced")

    def test_stale_old_files_are_removed_only_when_replaced(self):
        album_dir = os.path.join(self.dir, "Три дня дождя", "Старый")
        os.makedirs(album_dir)
        old_file = os.path.join(album_dir, "Привычка.mp3")
        with open(old_file, "wb") as f:
            f.write(b"x")

        t = self._track("Привычка", "Новый альбом")
        new_dir = mon._build_folder({"save_folder": self.dir},
                                    "Три дня дождя", "Новый альбом")
        new_file = os.path.join(new_dir, "Привычка.mp3")
        with open(new_file, "wb") as f:
            f.write(b"x")

        stale = mon._stale_files_to_remove(
            [(t, old_file)], "Три дня дождя", {"save_folder": self.dir})

        self.assertEqual([os.path.abspath(old_file)],
                         [os.path.abspath(p) for p in stale],
                         "the old wrong-version file is dropped once the "
                         "proper one exists")
        # The same-folder case must NOT be queued (that IS the new file):
        stale2 = mon._stale_files_to_remove(
            [(t, new_file)], "Три дня дождя", {"save_folder": self.dir})
        self.assertEqual(stale2, [])


if __name__ == "__main__":
    unittest.main()
