"""Свежесть 🔗-ссылки скачанного трека (0.5.78).

The 🔗 pill builds its link from the NEWEST tracks.db row for
(artist, track) — so every re-download (force, verifier replacement,
scan) refreshes the link automatically. Two guarantees here:

1. A Zvuk download (youtube_id column holds the zvuk-/numeric id) must
   never poison a same-named YouTube track's link — «watch?v=zvuk-…».
2. The newest REAL YouTube row wins: after a re-download the pill points
   to the video that is actually in the file now, not the old one."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db as db_mod      # noqa: E402
from core import library as lib_mod  # noqa: E402
from core import monitor           # noqa: E402
from core import tags as tags_mod  # noqa: E402


class ZvukIdsAreNotYoutube(unittest.TestCase):

    def test_is_youtube_id_rejects_zvuk_shapes(self):
        for bad in ("zvuk-123456", "123456", "zvuk-1"):
            self.assertFalse(tags_mod.is_youtube_id(bad), bad)
        for good in ("dQw4w9WgXcQ", "QtbnLnx5wEg"):
            self.assertTrue(tags_mod.is_youtube_id(good), good)


class AttachSkipsZvukRows(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()

    def tearDown(self):
        db_mod.DB_PATH = self._db

    def test_zvuk_row_does_not_shadow_the_youtube_link(self):
        # an older row with a REAL youtube id, then a NEWER zvuk download
        # of a same-named track — the pill must keep the YT link
        db_mod.add_track("Falling In Reverse", "Superhero",
                         "sp-1", "QtbnLnx5wEg", "/tmp/a.mp3", 200001)
        db_mod.add_track("Falling In Reverse", "Superhero",
                         "zvuk-555", "zvuk-555", "/tmp/b.mp3", 200002)
        lib = {"artists": [{"name": "Falling In Reverse",
                            "albums": [{"name": "Album",
                                        "tracks": [
                                            {"id": "sp-1",
                                             "name": "Superhero"},
                                            {"id": "zvuk-555",
                                             "name": "Superhero"}]}]}]}
        lib_mod.attach_source_urls(lib)
        trk_yt, trk_zv = lib["artists"][0]["albums"][0]["tracks"]
        self.assertEqual(trk_yt["source_url"],
                         "https://www.youtube.com/watch?v=QtbnLnx5wEg",
                         "the real YouTube link survives a newer zvuk row")
        self.assertEqual(trk_yt["source"], "youtube")
        self.assertEqual(trk_zv["source_url"],
                         "https://zvuk.com/track/555",
                         "zvuk tree ids are self-describing")

    def test_numeric_zvuk_id_is_also_skipped(self):
        db_mod.add_track("Altare", "Shine", "zvuk-9", "999999",
                         "/tmp/z.mp3", 200003)
        lib = {"artists": [{"name": "Altare",
                            "albums": [{"name": "A",
                                        "tracks": [{"id": "t1",
                                                    "name": "Shine"}]}]}]}
        lib_mod.attach_source_urls(lib)
        self.assertNotIn("source_url", lib["artists"][0]["albums"][0]
                         ["tracks"][0],
                         "a numeric zvuk id must not become watch?v=999999")

    def test_newest_real_youtube_row_wins(self):
        # the case from the report: the track was re-downloaded, the link
        # must show the video that is IN the file now
        db_mod.add_track("Altare", "Shine", "sp-1", "OLDVIDEO111",
                         "/tmp/old.mp3", 200004)
        db_mod.add_track("Altare", "Shine", "sp-1", "NEWVIDEO222",
                         "/tmp/new.mp3", 200005)
        lib = {"artists": [{"name": "Altare",
                            "albums": [{"name": "A",
                                        "tracks": [{"id": "sp-1",
                                                    "name": "Shine"}]}]}]}
        lib_mod.attach_source_urls(lib)
        self.assertEqual(lib["artists"][0]["albums"][0]["tracks"][0]
                         ["source_url"],
                         "https://www.youtube.com/watch?v=NEWVIDEO222")


class ZvukDownloadWritesNoYoutubeId(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.cfg = {"save_folder": self.dir, "audio_quality": "320"}

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_db_row_keeps_youtube_id_empty(self):
        import types

        def fake_dl(tid, out, quality=None, cfg=None):
            final = out + ".mp3"
            open(final, "w").close()

        fake_zvuk = types.ModuleType("core.zvuk")
        fake_zvuk._QUALITY_MAP = {"320": "high"}
        fake_zvuk.ZvukSource = lambda token=None, proxy=None: types.SimpleNamespace(
            download_audio=fake_dl, last_quality=None)
        with mock.patch.dict(sys.modules, {"core.zvuk": fake_zvuk}), \
                mock.patch.object(monitor.covers_mod, "get_cover_url",
                                  return_value=None), \
                mock.patch.object(monitor.tags_mod, "tag_mp3",
                                  return_value=True):
            monitor._zvuk_download("zvuk-777",
                                   os.path.join(self.dir, "Song"), None,
                                   "Altare", "Song", 200000, self.cfg)
        row = db_mod.get_row_by_spotify_id("zvuk-777")
        self.assertIsNotNone(row)
        self.assertEqual(row["youtube_id"], "",
                         "a Zvuk file has no YouTube video — the column "
                         "stays empty instead of holding the zvuk id")
        self.assertTrue(row["filepath"].endswith("Song.mp3"))


if __name__ == "__main__":
    unittest.main()
