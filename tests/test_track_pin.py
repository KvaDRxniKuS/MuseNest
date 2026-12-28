"""⚓ Свой источник для трека (0.5.79).

«добавим возможность указывать ссылку на ютуб видео вручную для трека,
если например в общем артист загружается на звуке а конкретный трек
хочется с ютуба»:

* POST /api/track/pin_source — нормализует ссылку (YouTube/Zvuk, никаких
  догадок), хранит в config.json «manual_tracks»; пустая ссылка снимает.
* Скан и форс берут ЗАКРЕПЛЁННЫЙ источник без поиска и матчера; при
  неудаче — обычный автоматический поток.
* Верификатор-валидация не трогает закреплённые треки (пользователь сам
  выбрал видео).
* Дерево аннотируется pinned_url — 🔗-пилюля показывает ⚓.
"""
import os
import shutil
import sys
import tempfile
import unittest
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db as db_mod        # noqa: E402
from core import library as lib_mod  # noqa: E402
from core import monitor             # noqa: E402
from core import status              # noqa: E402


class PinEndpoint(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        self.client = app_mod.app.test_client()
        self.saved = []

    def _cfg(self, manual=None):
        return {"save_folder": "/tmp/x", "manual_tracks": dict(manual or {})}

    def _patch_cfg(self, cfg):
        p = mock.patch.object(self.app.cfg_mod, "load_config",
                              side_effect=lambda: dict(cfg))
        p2 = mock.patch.object(self.app.cfg_mod, "save_config",
                               side_effect=lambda c: self.saved.append(dict(c)))
        p.start(); p2.start()
        self.addCleanup(p.stop); self.addCleanup(p2.stop)

    def test_youtube_link_is_normalized_and_saved(self):
        self._patch_cfg(self._cfg())
        res = self.client.post("/api/track/pin_source",
                               json={"track_id": "zvuk-555",
                                     "url": "https://youtu.be/dQw4w9WgXcQ"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["pinned"],
                         {"source": "youtube", "id": "dQw4w9WgXcQ"})
        self.assertEqual(self.saved[0]["manual_tracks"]["zvuk-555"],
                         {"source": "youtube", "id": "dQw4w9WgXcQ"})

    def test_zvuk_link_is_accepted(self):
        self._patch_cfg(self._cfg())
        res = self.client.post("/api/track/pin_source",
                               json={"track_id": "sp-1",
                                     "url": "https://zvuk.com/track/777"})
        self.assertEqual(res.get_json()["pinned"],
                         {"source": "zvuk", "id": "777"})

    def test_garbage_link_is_refused(self):
        self._patch_cfg(self._cfg())
        res = self.client.post("/api/track/pin_source",
                               json={"track_id": "sp-1", "url": "hello"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Не распознал", res.get_json()["message"])
        self.assertEqual(self.saved, [], "nothing saved on refusal")

    def test_empty_url_clears_the_pin(self):
        self._patch_cfg(self._cfg({"sp-1": {"source": "youtube",
                                            "id": "OLDVID00001"}}))
        res = self.client.post("/api/track/pin_source",
                               json={"track_id": "sp-1", "url": ""})
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.get_json()["pinned"])
        self.assertNotIn("sp-1", self.saved[0]["manual_tracks"])

    def test_clear_without_pin_is_a_noop(self):
        self._patch_cfg(self._cfg())
        res = self.client.post("/api/track/pin_source",
                               json={"track_id": "sp-1", "url": ""})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.saved, [], "no config write for a no-op")

    def test_missing_track_id_is_400(self):
        self._patch_cfg(self._cfg())
        res = self.client.post("/api/track/pin_source", json={"url": "x"})
        self.assertEqual(res.status_code, 400)


class PinnedDownloadFlow(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        status.reset_counters()
        self.addCleanup(status.reset_counters)
        self.addCleanup(setattr, db_mod, "DB_PATH", self._db)
        status.status["stop_requested"] = False
        self.cfg = {"save_folder": self.dir, "audio_quality": "320",
                    "blacklist": [],
                    "manual_tracks": {"zvuk-555":
                                      {"source": "youtube",
                                       "id": "EXACTVID001"}}}
        self.yt_calls = []

    def _patch_common(self):
        def fake_dl(url, out, quality=None, cfg=None):
            self.yt_calls.append((url, quality))
            open(out + ".mp3", "w").close()

        p1 = mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=fake_dl)
        p2 = mock.patch.object(monitor.tags_mod, "tag_mp3", return_value=True)
        p3 = mock.patch.object(monitor.covers_mod, "get_cover_url",
                               return_value=None)
        up = mock.MagicMock()
        zv = mock.MagicMock()
        p4 = mock.patch.object(lib_mod, "update_track_status", up)
        p5 = mock.patch.object(monitor, "_zvuk_download", zv)
        for p in (p1, p2, p3, p4, p5):
            p.start()
            self.addCleanup(p.stop)
        return up, zv, p4, p5

    def test_scan_uses_the_pinned_video_no_search(self):
        up, zv, p4, p5 = self._patch_common()
        track = {"id": "zvuk-555", "name": "Song", "album_name": "Alb",
                 "duration_ms": 200000}
        monitor.process_track(track, "Altare", self.cfg, 1)
        self.assertEqual(self.yt_calls,
                         [("https://www.youtube.com/watch?v=EXACTVID001",
                           "320")],
                         "the EXACT pinned video, quality from cfg")
        zv.assert_not_called(), "Zvuk must not run for a YT-pinned track"
        row = db_mod.get_row_by_spotify_id("zvuk-555")
        self.assertIsNotNone(row)
        self.assertEqual(row["youtube_id"], "EXACTVID001")
        up.assert_called_once()
        self.assertTrue(up.call_args.kwargs.get("downloaded"))
        self.assertEqual(status.status.get("downloaded"), 1)

    def test_pinned_failure_falls_back_to_automatic_flow(self):
        up, zv, p4, p5 = self._patch_common()

        def flaky(url, out, quality=None, cfg=None):
            self.yt_calls.append(url)
            raise RuntimeError("video removed")

        with mock.patch.object(monitor.yt_mod, "download_audio",
                               side_effect=flaky):
            track = {"id": "zvuk-555", "name": "Song", "album_name": "Alb",
                     "duration_ms": 200000}
            monitor.process_track(track, "Altare", self.cfg, 1)
        self.assertEqual(self.yt_calls,
                         ["https://www.youtube.com/watch?v=EXACTVID001"],
                         "the pinned video was attempted first")
        zv.assert_called_once(),
        "the automatic flow (Zvuk for a zvuk artist) ran after the pin died"
        up.assert_not_called(), "the fallback did not report a download"

    def test_force_uses_the_pinned_video(self):
        up, zv, p4, p5 = self._patch_common()
        tm = {"artist": "Altare", "album": "Alb", "track_name": "Song",
              "track_id": "zvuk-555", "duration_ms": 200000}
        res = monitor.force_download_tracks([tm], self.cfg, 100)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["ok"])
        self.assertIn("⚓", res[0]["message"])
        self.assertIn("EXACTVID001", res[0]["message"])
        self.assertEqual(self.yt_calls,
                         [("https://www.youtube.com/watch?v=EXACTVID001",
                           "320")])
        zv.assert_not_called()

    def test_zvuk_pin_on_a_youtube_track_uses_zvuk(self):
        self.cfg["manual_tracks"] = {"sp-1": {"source": "zvuk",
                                              "id": "777"}}
        up, zv, p4, p5 = self._patch_common()

        def fake_zvuk(tid, out, album, artist, name, dur, cfg, spotify_id=None):
            open(out + ".mp3", "w").close()
            self.assertEqual(tid, "777")
            self.assertEqual(spotify_id, "sp-1",
                             "the db row must carry the TREE track id")
            return out + ".mp3"

        zv.side_effect = fake_zvuk
        with mock.patch.object(monitor.yt_mod, "download_audio") as ytdl:
            track = {"id": "sp-1", "name": "Song", "album_name": "Alb",
                     "duration_ms": 200000}
            monitor.process_track(track, "Altare", self.cfg, 1)
        ytdl.assert_not_called()
        zv.assert_called_once()
        self.assertEqual(zv.call_args.kwargs.get("spotify_id"), "sp-1",
                         "the db row must be keyed by the TREE track id")

    def test_zvuk_download_writes_the_tree_id_row(self):
        """The real _zvuk_download honours spotify_id — a pin on a
        non-zvuk tree track keys the db row by the TREE id."""
        import core.zvuk as zv_mod

        def fake_dl(tid, out, quality=None, cfg=None):
            open(out + ".mp3", "w").close()

        with mock.patch.object(zv_mod.ZvukSource, "download_audio",
                               side_effect=fake_dl), \
                mock.patch.object(monitor.covers_mod, "get_cover_url",
                                  return_value=None), \
                mock.patch.object(monitor.tags_mod, "tag_mp3",
                                  return_value=True):
            monitor._zvuk_download("777", os.path.join(self.dir, "Song"),
                                   "Alb", "Altare", "Song", 200000,
                                   dict(self.cfg), spotify_id="sp-1")
        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertIsNotNone(row, "db row keyed by the tree id, not by 777")
        self.assertEqual(row["youtube_id"], "")


class ValidationAndTree(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.addCleanup(setattr, db_mod, "DB_PATH", self._db)

    def test_validate_skips_pinned_tracks(self):
        cfg = {"save_folder": "/tmp/x",
               "manual_tracks": {"sp-1": {"source": "youtube",
                                          "id": "CHOSE00001"}}}
        with mock.patch.object(monitor.db_mod, "get_row_by_spotify_id") as gr:
            res = monitor._validate_downloaded(
                "Altare", [{"id": "sp-1", "name": "Song"}], cfg)
        self.assertEqual(res, [])
        gr.assert_not_called(),
        "a pinned track never reaches the auto-replacement checks"

    def test_attach_annotates_pinned_track(self):
        cfg = {"save_folder": "/tmp/x",
               "manual_tracks": {"sp-9": {"source": "youtube",
                                          "id": "PINNED00001"}}}
        lib = {"artists": [{"name": "Altare",
                            "albums": [{"name": "A",
                                        "tracks": [{"id": "sp-9",
                                                    "name": "Song"}]}]}]}
        with mock.patch.object(lib_mod.cfg_mod, "load_config",
                               side_effect=lambda: dict(cfg)):
            lib_mod.attach_source_urls(lib)
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertEqual(trk["pinned_url"],
                         "https://www.youtube.com/watch?v=PINNED00001")
        self.assertEqual(trk["pinned_source"], "youtube")
        self.assertEqual(trk["source_url"], trk["pinned_url"],
                         "not-downloaded pinned track still shows the link")

    def test_attach_without_pin_keeps_tree_clean(self):
        lib = {"artists": [{"name": "Altare",
                            "albums": [{"name": "A",
                                        "tracks": [{"id": "sp-1",
                                                    "name": "Song"}]}]}]}
        with mock.patch.object(lib_mod.cfg_mod, "load_config",
                               return_value={}):
            lib_mod.attach_source_urls(lib)
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertNotIn("pinned_url", trk)


if __name__ == "__main__":
    unittest.main()
