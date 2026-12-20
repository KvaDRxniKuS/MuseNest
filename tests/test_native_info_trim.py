"""Предпросмотр и обрезка in/out в нативном загрузчике (0.5.77).

«предпросмотр? обрезка in out?»: по вставленной ссылке карточка показывает
обложку/название/канал/длительность (/api/native/info, кеш 10 минут), а
галочка «Обрезать фрагмент» маппит границы in/out в --download-sections
(пустое начало = с начала, пустое конец = до конца, «точная резка» —
--force-keyframes-at-cuts). Мусор в границах отказывается, конец раньше
начала — ошибка с человеческим текстом."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import native_dl as nd  # noqa: E402

CFG = {"save_folder": "/tmp/dl"}


class Timestamps(unittest.TestCase):

    def test_formats(self):
        for raw, want in (("90", 90), ("1:30", 90), ("0:01:30", 90),
                          ("2:00:05", 7205), ("75.5", None)):
            ok, v = nd._parse_timestamp(raw)
            self.assertEqual((ok, v), (True, want) if want is not None
                             else (False, None), raw)

    def test_empty_is_an_open_edge(self):
        self.assertEqual(nd._parse_timestamp(""), (True, None))
        self.assertEqual(nd._parse_timestamp("   "), (True, None))

    def test_garbage_refused(self):
        for raw in ("abc", "1:2:3:4", "-5", "0x10", "1:2a"):
            self.assertEqual(nd._parse_timestamp(raw), (False, None), raw)


class TrimArgs(unittest.TestCase):

    def test_both_bounds(self):
        argv = nd.build_args({"trim": True, "trim_start": "1:30",
                              "trim_end": "4:00"}, CFG)
        i = argv.index("--download-sections")
        self.assertEqual(argv[i + 1], "*90-240")

    def test_only_start_is_open_ended(self):
        argv = nd.build_args({"trim": True, "trim_start": "90"}, CFG)
        self.assertIn("*90-inf", argv)

    def test_only_end_starts_at_zero(self):
        argv = nd.build_args({"trim": True, "trim_end": "240"}, CFG)
        self.assertIn("*0-240", argv)

    def test_keyframes_flag(self):
        argv = nd.build_args({"trim": True, "trim_start": "0:00",
                              "trim_end": "1:00", "trim_keyframes": True}, CFG)
        self.assertIn("--force-keyframes-at-cuts", argv)
        argv = nd.build_args({"trim": True, "trim_start": "10",
                              "trim_end": "20"}, CFG)
        self.assertNotIn("--force-keyframes-at-cuts", argv)

    def test_enabled_but_empty_is_a_noop(self):
        argv = nd.build_args({"trim": True}, CFG)
        self.assertNotIn("--download-sections", argv)

    def test_garbage_bound_raises(self):
        with self.assertRaises(ValueError):
            nd.build_args({"trim": True, "trim_start": "abc",
                           "trim_end": "30"}, CFG)

    def test_end_before_start_raises(self):
        with self.assertRaises(ValueError):
            nd.build_args({"trim": True, "trim_start": "2:00",
                           "trim_end": "1:00"}, CFG)

    def test_trim_works_in_audio_mode(self):
        argv = nd.build_args({"mode": "audio", "trim": True,
                              "trim_start": "10", "trim_end": "20"}, CFG)
        self.assertIn("-x", argv)
        self.assertIn("*10-20", argv)

    def test_preview_shows_the_section(self):
        cmd = nd.command_preview("https://youtu.be/x",
                                 {"trim": True, "trim_start": "0:10",
                                  "trim_end": "0:20"}, CFG)
        self.assertIn("--download-sections '*10-20'", cmd)


class FetchInfo(unittest.TestCase):

    INFO = {"title": "Zombified", "channel": "Falling In Reverse",
            "duration": 217, "thumbnail": "https://i.ytimg.com/vi/x/hq.jpg",
            "webpage_url": "https://www.youtube.com/watch?v=x",
            "view_count": 42, "upload_date": "20211028"}

    def setUp(self):
        nd._INFO_CACHE.clear()

    def _patch(self, instantiations):
        inst = instantiations
        info_d = dict(self.INFO)

        class FakeYDL:
            def __init__(self, opts):
                inst.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return dict(info_d)

        return FakeYDL

    def test_fields_mapped_and_cached(self):
        inst = []
        fake = SimpleNamespace(YoutubeDL=self._patch(inst))
        with mock.patch.dict(sys.modules, {"yt_dlp": fake}), \
                mock.patch.object(nd, "cfg_mod") as cm:
            cm.load_config.return_value = dict(CFG)
            info = nd.fetch_info("https://youtu.be/x")
            self.assertEqual(info["title"], "Zombified")
            self.assertEqual(info["channel"], "Falling In Reverse")
            self.assertEqual(info["duration"], 217)
            self.assertIn("hq.jpg", info["thumbnail"])
            # cached: the second call does not extract again
            nd.fetch_info("https://youtu.be/x")
        self.assertEqual(len(inst), 1)

    def test_bad_url_is_valueerror(self):
        with self.assertRaises(ValueError):
            nd.fetch_info("junk")

    def test_extraction_failure_is_runtimeerror(self):
        class Boom:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                raise RuntimeError("Some network woe")
        fake = SimpleNamespace(YoutubeDL=Boom)
        with mock.patch.dict(sys.modules, {"yt_dlp": fake}), \
                mock.patch.object(nd, "cfg_mod") as cm:
            cm.load_config.return_value = dict(CFG)
            with self.assertRaises(RuntimeError) as ctx:
                nd.fetch_info("https://youtu.be/e")
        self.assertIn("Не получить данные видео", str(ctx.exception))


class InfoEndpoint(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        self.client = app_mod.app.test_client()

    def test_ok_payload(self):
        with mock.patch.object(self.app.native_dl, "fetch_info",
                               return_value={"title": "T", "duration": 10}):
            res = self.client.post("/api/native/info",
                                   json={"url": "https://youtu.be/x"})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["title"], "T")

    def test_bad_url_400(self):
        res = self.client.post("/api/native/info", json={"url": "junk"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Некорректная ссылка", res.get_json()["message"])

    def test_extraction_error_502(self):
        with mock.patch.object(self.app.native_dl, "fetch_info",
                               side_effect=RuntimeError("нет сети")):
            res = self.client.post("/api/native/info",
                                   json={"url": "https://youtu.be/x"})
        self.assertEqual(res.status_code, 502)
        self.assertIn("нет сети", res.get_json()["message"])


if __name__ == "__main__":
    unittest.main()
