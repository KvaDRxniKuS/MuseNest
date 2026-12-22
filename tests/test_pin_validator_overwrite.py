"""⚓-пин против валидатора и «перезапиши этот файл» (0.5.80).

Two guarantees requested after 0.5.79:

1. «есть ли проверка на то установлена ли ссылка вручную? чтобы избежать
   затирания валидаторами» — the verifier («Сверить файлы») NEVER deletes
   a pinned track's file: the pinned video may legitimately differ from
   the Spotify metadata (duration/qualifiers), and deleting it would loop
   (scan re-downloads the pinned video → verifier deletes again). The
   report carries pinned_skipped.
2. «работает ли форс загрузка после смены ссылки как "перезапиши этот
   файл"» — YES: the pinned download removes the stale target first
   (yt-dlp would otherwise skip the existing file), so 💥 after changing
   the link replaces the old file with the new video.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db as db_mod        # noqa: E402
from core import library as lib_mod  # noqa: E402
from core import monitor             # noqa: E402
from core import verifier as ver_mod  # noqa: E402
from core import status              # noqa: E402

CFG = {"save_folder": "/tmp/x", "audio_quality": "320",
       "manual_tracks": {"sp-1": {"source": "youtube", "id": "CHOSE00001"}}}


class VerifierSparesPinned(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.addCleanup(setattr, db_mod, "DB_PATH", self._db)

    def test_duration_mismatch_does_not_delete_a_pinned_file(self):
        # a pinned file whose duration is way off the metadata: the
        # verifier must leave it alone (the user chose this video)
        path = os.path.join(self.dir, "Song.mp3")
        open(path, "w").close()
        db_mod.add_track("Altare", "Song", "sp-1", "CHOSE00001",
                         path, 200000)
        cfg = dict(CFG, save_folder=self.dir)
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=999), \
                mock.patch.object(ver_mod, "verify_file") as vf:
            vf.return_value = {"ok": False, "code": "duration",
                               "detail": "расхождение 799 с", "duration": 999,
                               "verifier": 1}
            stats = lib_mod.repair_library_files(cfg)
        self.assertTrue(os.path.exists(path),
                        "the pinned file must survive the verifier")
        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertIsNotNone(row, "the db row must survive too")
        self.assertEqual(stats.get("pinned_skipped"), 1)
        vf.assert_not_called()

    def test_unpinned_track_is_still_verified(self):
        # the neighbouring non-pinned track goes through the verifier as
        # before — the exemption is for pins only
        path = os.path.join(self.dir, "Other.mp3")
        open(path, "w").close()
        db_mod.add_track("Altare", "Other", "sp-2", "OTHERID00001",
                         path, 200000)
        cfg = dict(CFG, save_folder=self.dir)
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=999), \
                mock.patch.object(ver_mod, "verify_file",
                                  return_value={
                                      "ok": False, "code": "duration",
                                      "detail": "расхождение",
                                      "duration": 999, "verifier": 1}):
            stats = lib_mod.repair_library_files(cfg)
        self.assertFalse(os.path.exists(path),
                         "a non-pinned duration-mismatch file is deleted")
        self.assertEqual(stats.get("pinned_skipped"), 0)
        self.assertEqual(stats.get("metadata_deleted"), 1)

    def test_no_pins_still_verifies_everything(self):
        path = os.path.join(self.dir, "Third.mp3")
        open(path, "w").close()
        db_mod.add_track("Altare", "Third", "sp-3", "THIRDID00001",
                         path, 200000)
        cfg = dict(CFG, save_folder=self.dir)
        cfg.pop("manual_tracks")
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=999), \
                mock.patch.object(ver_mod, "verify_file",
                                  return_value={
                                      "ok": False, "code": "duration",
                                      "detail": "расхождение",
                                      "duration": 999, "verifier": 1}):
            stats = lib_mod.repair_library_files(cfg)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(stats.get("metadata_deleted"), 1)


class PinnedForceOverwrites(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.addCleanup(setattr, db_mod, "DB_PATH", self._db)
        status.reset_counters()
        self.addCleanup(status.reset_counters)
        self.seen = {}
        self.deleted = []

    def _cfg(self, video):
        return {"save_folder": self.dir, "audio_quality": "320",
                "manual_tracks": {"sp-1": {"source": "youtube",
                                           "id": video}}}

    def test_stale_file_is_removed_before_the_new_download(self):
        folder = os.path.join(self.dir, "Altare", "Alb")
        os.makedirs(folder)
        old = os.path.join(folder, "Song.mp3")
        with open(old, "w") as f:
            f.write("OLD VIDEO DATA")
        db_mod.add_track("Altare", "Song", "sp-1", "OLDVID00001",
                         old, 200000)

        def fake_dl(url, out, quality=None, cfg=None):
            self.seen["url"] = url
            # yt-dlp semantics: it writes the target fresh — pretend it
            # replaced the content
            with open(out + ".mp3", "w") as f:
                f.write("NEW VIDEO DATA")

        with mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=fake_dl), \
                mock.patch.object(monitor.tags_mod, "tag_mp3",
                                  return_value=True), \
                mock.patch.object(monitor.covers_mod, "get_cover_url",
                                  return_value=None), \
                mock.patch.object(monitor.os, "remove",
                                  side_effect=lambda p:
                                  self.deleted.append(p)):
            monitor._pinned_download(
                ("youtube", "NEWVID00001"), "Altare", "Alb", "Song",
                200000, self._cfg("NEWVID00001"), 100, spotify_id="sp-1")
        self.assertIn(old, self.deleted,
                      "the stale file must be removed first")
        self.assertEqual(self.seen["url"],
                         "https://www.youtube.com/watch?v=NEWVID00001")
        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertEqual(row["youtube_id"], "NEWVID00001",
                         "the db row follows the new pinned video")
        self.assertEqual(row["filepath"], old,
                         "same path — same library slot, new content")

    def test_force_flow_uses_the_new_pin(self):
        # end-to-end: pin changed → 💥 → _force_one takes the NEW video
        folder = os.path.join(self.dir, "Altare", "Alb")
        os.makedirs(folder)
        old = os.path.join(folder, "Song.mp3")
        open(old, "w").close()
        db_mod.add_track("Altare", "Song", "sp-1", "OLDVID00001",
                         old, 200000)

        cfg = self._cfg("NEWVID00001")
        with mock.patch.object(monitor.yt_mod, "download_audio") as dl, \
                mock.patch.object(monitor.tags_mod, "tag_mp3",
                                  return_value=True), \
                mock.patch.object(monitor.covers_mod, "get_cover_url",
                                  return_value=None), \
                mock.patch.object(monitor.os, "remove") as rm:
            res = monitor.force_download_tracks(
                [{"artist": "Altare", "album": "Alb", "track_name": "Song",
                  "track_id": "sp-1", "duration_ms": 200000}], cfg, 100)
        self.assertTrue(res[0]["ok"])
        self.assertIn("⚓", res[0]["message"])
        url = dl.call_args.args[0]
        self.assertIn("NEWVID00001", url,
                      "the NEW pinned video, not the old one")
        self.assertNotIn("OLDVID00001", url)
        rm.assert_called_once(), "the stale file is overwritten"

    def test_no_stale_file_is_a_clean_download(self):
        with mock.patch.object(monitor.yt_mod, "download_audio") as dl, \
                mock.patch.object(monitor.tags_mod, "tag_mp3",
                                  return_value=True), \
                mock.patch.object(monitor.covers_mod, "get_cover_url",
                                  return_value=None), \
                mock.patch.object(monitor.os, "remove") as rm:
            monitor._pinned_download(
                ("youtube", "BRANDNEW001"), "Altare", "Alb", "Fresh",
                200000, self._cfg("BRANDNEW001"), 100, spotify_id="sp-1")
        rm.assert_not_called(), "nothing to remove on a fresh download"
        dl.assert_called_once()


if __name__ == "__main__":
    unittest.main()
