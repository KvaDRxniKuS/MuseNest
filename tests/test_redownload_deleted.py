"""«Удалил все файлы — а перекачивать нечего» и «чужая песня» в базе.

Deleting downloaded files by hand must mean a real re-download: the scan
skip-check (db.is_downloaded) used to trust the ROW alone, so tracks with a
stale filepath never re-downloaded. And the wrong-version validator now also
catches a song by a completely different artist (the Masked Wolf case),
while a missing file is never validated (the normal path re-downloads it —
no double-download race).
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor as mon  # noqa: E402
from core import db as db_mod  # noqa: E402
from core import tags as tags_mod  # noqa: E402


class IsDownloadedChecksTheFile(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.file = os.path.join(self.dir, "Трек.mp3")
        with open(self.file, "wb") as f:
            f.write(b"mp3")

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_stale_row_does_not_block_the_re_download(self):
        db_mod.add_track("Bad Wolves", "Galactic Emotion №1. Mano", "sp-1",
                         "vid0000001", self.file, 180000)
        self.assertTrue(db_mod.is_downloaded("sp-1"))

        os.remove(self.file)   # the user wiped the files

        self.assertFalse(db_mod.is_downloaded("sp-1"),
                         "the row alone must not count as downloaded")

    def test_no_row_at_all(self):
        self.assertFalse(db_mod.is_downloaded("nope"))

    def test_empty_filepath_stored(self):
        db_mod.add_track("Артист", "Трек", "sp-2", "vid0000002", "", 180000)
        self.assertFalse(db_mod.is_downloaded("sp-2"))


class ValidatorVsMissingAndWrongSongs(unittest.TestCase):

    TRACK = {"id": "sp-3", "name": "Galactic Emotion №1. Mano",
             "album_name": ""}
    MASKED_WOLF = ("Masked Wolf - Astronaut In The Ocean "
                   "(Official Music Video)")
    PROPER = "Bad Wolves - Galactic Emotion №1. Mano (Official Audio)"

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _row_for(self, path):
        db_mod.add_track("Bad Wolves", self.TRACK["name"], "sp-3",
                         "vid00000003", path, 180000)
        return mon.db_mod.get_row_by_spotify_id("sp-3")

    def test_a_missing_file_is_never_validated(self):
        row = self._row_for(os.path.join(self.dir, "gone.mp3"))
        calls = []

        with mock.patch.object(mon.yt_mod, "fetch_video_title",
                               side_effect=lambda *a, **k: calls.append(1)
                               or self.PROPER):
            res = mon._validate_downloaded("Bad Wolves", [self.TRACK], {})

        self.assertEqual(res, [],
                         "the normal scan path re-downloads missing files")
        self.assertEqual(calls, [],
                         "fetching a title for a missing file is wasted work")

    def test_a_song_by_a_different_artist_is_replaced(self):
        real = os.path.join(self.dir, "wrong.mp3")
        with open(real, "wb") as f:
            f.write(b"mp3")
        self._row_for(real)

        with mock.patch.object(mon.yt_mod, "fetch_video_title",
                               return_value=self.MASKED_WOLF):
            res = mon._validate_downloaded("Bad Wolves", [self.TRACK], {})

        self.assertEqual(len(res), 1,
                         "Masked Wolf instead of Bad Wolves is replaceable")
        self.assertEqual(res[0][1], real)

    def test_the_proper_title_stays_alone(self):
        real = os.path.join(self.dir, "ok.mp3")
        with open(real, "wb") as f:
            f.write(b"mp3")
        self._row_for(real)

        with mock.patch.object(mon.yt_mod, "fetch_video_title",
                               return_value=self.PROPER):
            res = mon._validate_downloaded("Bad Wolves", [self.TRACK], {})

        self.assertEqual(res, [])

    def test_non_youtube_rows_are_untouched(self):
        real = os.path.join(self.dir, "zvuk.mp3")
        with open(real, "wb") as f:
            f.write(b"mp3")
        db_mod.add_track("Bad Wolves", self.TRACK["name"], "sp-3",
                         "zvuk-12345", real, 180000)
        self.assertFalse(tags_mod.is_youtube_id("zvuk-12345"))

        with mock.patch.object(mon.yt_mod, "fetch_video_title",
                               return_value=self.MASKED_WOLF) as p:
            res = mon._validate_downloaded("Bad Wolves", [self.TRACK], {})

        self.assertEqual(res, [])
        p.assert_not_called()


if __name__ == "__main__":
    unittest.main()
