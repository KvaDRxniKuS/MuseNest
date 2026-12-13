"""Manual one-off track download (0.5.67): «как просто скачивалка».

A pasted YouTube/Zvuk link goes through the SAME pipelines as library
downloads (pacing, proxy, tags) and lands in save_folder with proper ID3
tags + a tracks.db row, so the library import/verification picks it up.
An unrecognized link is refused — never guessed."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor  # noqa: E402
from core import youtube as yt_mod  # noqa: E402
from core import db as db_mod  # noqa: E402


class UrlParsing(unittest.TestCase):

    def test_youtube_variants(self):
        for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "https://youtube.com/watch?v=dQw4w9WgXcQ&t=30s",
                    "https://youtu.be/dQw4w9WgXcQ",
                    "https://m.youtube.com/shorts/dQw4w9WgXcQ",
                    "https://www.youtube.com/live/dQw4w9WgXcQ?feature=share"):
            self.assertEqual(yt_mod.normalize_manual_track_url(url),
                             ("youtube", "dQw4w9WgXcQ"), url)

    def test_zvuk_variants(self):
        for v in ("https://zvuk.com/track/123456",
                  "https://zvuk.com/track/123456/?utm=x",
                  "zvuk-123456", "123456"):
            self.assertEqual(yt_mod.normalize_manual_track_url(v),
                             ("zvuk", "123456"), v)

    def test_garbage_is_refused(self):
        for v in ("", "hello", "https://vk.com/audio1",
                  "https://youtube.com/channel/UCxxx",
                  "watch?v=short", "javascript:alert(1)"):
            self.assertIsNone(yt_mod.normalize_manual_track_url(v), v)


class ManualDownload(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.cfg = {"save_folder": self.dir, "audio_quality": "320"}

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_youtube_download_lands_tagged_in_save_folder(self):
        expected = os.path.join(self.dir, "Altare", "Shine.mp3")

        def fake_dl(url, out_no_ext, quality="320", progress_hook=None,
                    cfg=None):
            os.makedirs(os.path.dirname(expected), exist_ok=True)
            with open(expected, "wb") as f:
                f.write(b"mp3")

        with mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=fake_dl) as dl, \
                mock.patch.object(monitor.tags_mod, "tag_mp3") as tag, \
                mock.patch.object(monitor.status, "log"):
            res = monitor.manual_download(
                "youtube", "dQw4w9WgXcQ", "Altare", "Shine", self.cfg)

        self.assertTrue(res["ok"])
        self.assertEqual(res["source"], "youtube")
        self.assertEqual(res["path"], expected)
        dl.assert_called_once()
        self.assertIn("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                      dl.call_args.args[0])
        tag.assert_called_once()

        row = db_mod.get_row_by_spotify_id("manual-yt-dQw4w9WgXcQ")
        self.assertIsNotNone(row)
        self.assertEqual(row["filepath"], expected)

    def test_zvuk_goes_through_the_zvuk_pipeline(self):
        with mock.patch.object(monitor, "_zvuk_download",
                               return_value=os.path.join(
                                   self.dir, "FFH", "Song.mp3")) as zd:
            res = monitor.manual_download("zvuk", "123456", "FFH", "Song",
                                          self.cfg)

        self.assertTrue(res["ok"])
        self.assertEqual(res["source"], "zvuk")
        zd.assert_called_once()
        self.assertEqual(zd.call_args.args[0], "123456")
        self.assertEqual(os.path.dirname(zd.call_args.args[1]),
                         os.path.join(self.dir, "FFH"))

    def test_empty_names_get_defaults(self):
        def fake_dl(url, out_no_ext, quality="320", progress_hook=None,
                    cfg=None):
            os.makedirs(os.path.dirname(out_no_ext + ".mp3"), exist_ok=True)
            with open(out_no_ext + ".mp3", "wb") as f:
                f.write(b"mp3")

        with mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=fake_dl), \
                mock.patch.object(monitor.tags_mod, "tag_mp3") as tag, \
                mock.patch.object(monitor.status, "log"):
            res = monitor.manual_download("youtube", "dQw4w9WgXcQ", "", "",
                                          self.cfg)

        self.assertTrue(res["ok"])
        self.assertEqual(res["path"], os.path.join(
            self.dir, "Ручная загрузка.mp3"))
        self.assertEqual(tag.call_args.args[1:3],
                         ("Ручная загрузка", "Ручная загрузка"))

    def test_failure_reports_the_message(self):
        with mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=RuntimeError("HTTP 403")), \
                mock.patch.object(monitor.status, "log"):
            res = monitor.manual_download("youtube", "bad", "A", "T",
                                          self.cfg)

        self.assertFalse(res["ok"])
        self.assertIn("HTTP 403", res["message"])

    def test_stop_requested_is_not_an_error(self):
        monitor.status.status["stop_requested"] = True
        try:
            with mock.patch.object(monitor.yt_mod, "download_audio",
                                   side_effect=RuntimeError("cancelled")), \
                    mock.patch.object(monitor.status, "log"):
                res = monitor.manual_download("youtube", "bad", "A", "T",
                                              self.cfg)
        finally:
            monitor.status.status["stop_requested"] = False

        self.assertFalse(res["ok"])
        self.assertIn("Остановлено", res["message"])



class Endpoint(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.client = app_mod.app.test_client()

    def test_refuses_an_unrecognized_link(self):
        res = self.client.post("/api/manual_download",
                               json={"url": "https://vk.com/x"})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.get_json()["ok"])

    def test_queues_a_job_for_a_valid_link(self):
        res = self.client.post("/api/manual_download",
                               json={"url": "https://zvuk.com/track/42",
                                     "artist": "FFH", "name": "Song"})
        payload = res.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kind"], "zvuk")
        self.assertEqual(payload["track_id"], "42")
        self.assertTrue(payload["job_id"])


if __name__ == "__main__":
    unittest.main()
