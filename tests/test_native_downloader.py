"""Нативный загрузчик видео (0.5.75) — вкладка в духе Stacher.

Настоящий yt-dlp запускается как subprocess со ВСЕМИ аргументами:
человекочитаемые опции UI маппятся в argv в core/native_dl.py, свободное
поле «дополнительные аргументы» проходит через shlex и добавляется
последним. Прогресс — машинные строки PROG|… из --progress-template,
готовые файлы — строки --print after_move:filepath."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import native_dl as nd  # noqa: E402


CFG = {"save_folder": "/tmp/musenest-dl",
       "youtube_proxy": "socks5://127.0.0.1:40000"}


class UrlRules(unittest.TestCase):

    def test_http_urls_pass(self):
        for u in ("https://www.youtube.com/watch?v=abc",
                  "http://youtu.be/x", "https://example.com/a/b?c=1"):
            self.assertEqual(nd.normalize_url(u), u)

    def test_junk_is_refused(self):
        for u in ("", "  ", "youtube.com/watch", "ftp://x", "file:///etc",
                  "javascript:alert(1)"):
            self.assertIsNone(nd.normalize_url(u), u)


class ArgBuilding(unittest.TestCase):

    def test_video_best_defaults(self):
        argv = nd.build_args({"mode": "video"}, CFG)
        self.assertIn("-f", argv)
        self.assertIn("bv*+ba/b", argv)
        self.assertNotIn("height<=", " ".join(argv))
        self.assertEqual(argv[argv.index("-P") + 1], "/tmp/musenest-dl")
        self.assertIn("-o", argv)
        self.assertEqual(argv[argv.index("-o") + 1], nd._DEFAULT_TEMPLATE)
        self.assertIn("--no-playlist", argv)
        self.assertIn("--proxy", argv)
        self.assertEqual(argv[argv.index("--proxy") + 1],
                         "socks5h://127.0.0.1:40000")

    def test_quality_caps_height_for_video(self):
        argv = nd.build_args({"mode": "video", "quality": "1080"}, CFG)
        self.assertIn("bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b", argv)

    def test_audio_mode_converts(self):
        argv = nd.build_args({"mode": "audio", "audio_format": "opus"}, CFG)
        self.assertIn("-x", argv)
        self.assertEqual(argv[argv.index("--audio-format") + 1], "opus")
        self.assertNotIn("-f", argv)

    def test_audio_best_skips_conversion(self):
        argv = nd.build_args({"mode": "audio", "audio_format": "best"}, CFG)
        self.assertIn("-x", argv)
        self.assertNotIn("--audio-format", argv)

    def test_video_only_has_no_audio_stream(self):
        argv = nd.build_args({"mode": "video_only", "quality": "720"}, CFG)
        self.assertEqual(argv[argv.index("-f") + 1], "bv*[height<=720]")
        self.assertNotIn("-x", argv)

    def test_container_merge(self):
        argv = nd.build_args({"mode": "video", "container": "mkv"}, CFG)
        self.assertEqual(argv[argv.index("--merge-output-format") + 1], "mkv")

    def test_playlist_variants(self):
        self.assertIn("--no-playlist",
                      nd.build_args({"playlist": "single"}, CFG))
        self.assertIn("--yes-playlist",
                      nd.build_args({"playlist": "full"}, CFG))
        argv = nd.build_args({"playlist": "first:5"}, CFG)
        self.assertEqual(argv[argv.index("--playlist-items") + 1], "1:5")
        argv = nd.build_args({"playlist": "last:10"}, CFG)
        self.assertEqual(argv[argv.index("--playlist-items") + 1], "-10:-1")

    def test_subs_metadata_thumbnail(self):
        argv = nd.build_args({"embed_metadata": True, "embed_thumbnail": True,
                              "embed_subs": True, "subs_lang": "ru,en",
                              "subs_auto": True}, CFG)
        for flag in ("--embed-metadata", "--embed-thumbnail", "--embed-subs",
                     "--write-auto-subs"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--sub-langs") + 1], "ru,en")

    def test_network_limits(self):
        argv = nd.build_args({"rate_limit": "5M",
                              "concurrent_fragments": "8"}, CFG)
        self.assertEqual(argv[argv.index("--limit-rate") + 1], "5M")
        self.assertEqual(argv[argv.index("--concurrent-fragments") + 1], "8")

    def test_fragments_one_is_omitted(self):
        self.assertNotIn("--concurrent-fragments",
                         nd.build_args({"concurrent_fragments": "1"}, CFG))

    def test_cookies_from_browser(self):
        argv = nd.build_args({"cookies_browser": "chrome"}, CFG)
        self.assertEqual(argv[argv.index("--cookies-from-browser") + 1],
                         "chrome")

    def test_subfolder_is_sanitized_inside_save_folder(self):
        argv = nd.build_args({"folder": "YouTube/Music"}, CFG)
        self.assertEqual(argv[argv.index("-P") + 1],
                         os.path.join("/tmp/musenest-dl", "YouTube", "Music"))
        argv = nd.build_args({"folder": "..\\evil//bad"}, CFG)
        self.assertTrue(argv[argv.index("-P") + 1]
                        .startswith("/tmp/musenest-dl"),
                        "traversal parts must be dropped")

    def test_absolute_folder_passes_as_is(self):
        argv = nd.build_args({"folder": "/mnt/media/ytdl"}, CFG)
        self.assertEqual(argv[argv.index("-P") + 1], "/mnt/media/ytdl")

    def test_custom_template(self):
        argv = nd.build_args({"filename_template": "%(channel)s/%(title)s.%(ext)s"}, CFG)
        self.assertEqual(argv[argv.index("-o") + 1],
                         "%(channel)s/%(title)s.%(ext)s")

    def test_extra_args_go_last_and_shlex(self):
        argv = nd.build_args(
            {"extra_args": '--write-description "--fragments 1 2"'}, CFG)
        self.assertEqual(argv[-2:],
                         ["--write-description", "--fragments 1 2"])

    def test_broken_quotes_are_a_clear_error(self):
        with self.assertRaises(ValueError):
            nd.build_args({"extra_args": "--bad 'quote"}, CFG)

    def test_unknown_keys_and_values_fall_back(self):
        argv = nd.build_args({"mode": "hacker", "quality": "99999",
                              "playlist": "tomorrow", "rate_limit": "!!"},
                             CFG)
        self.assertIn("--no-playlist", argv)      # default playlist
        self.assertNotIn("--limit-rate", argv)
        self.assertNotIn("--playlist-items", argv)
        self.assertNotIn("height<=99999", " ".join(argv))


class MachineArgsAndPreview(unittest.TestCase):

    def test_machine_flags_and_url(self):
        url = "https://www.youtube.com/watch?v=abc"
        argv = nd.machine_args(url, {"mode": "video"}, CFG)
        self.assertEqual(argv[-1], url)
        for flag in ("--newline", "--progress", "--progress-template",
                     "--print", "after_move:filepath", "--no-simulate"):
            self.assertIn(flag, argv)

    def test_preview_hides_wrapper_flags_and_shows_url(self):
        cmd = nd.command_preview("https://www.youtube.com/watch?v=abc",
                                 {"mode": "video"}, CFG)
        self.assertTrue(cmd.startswith("yt-dlp "))
        self.assertIn("https://www.youtube.com/watch?v=abc", cmd)
        self.assertNotIn("--progress-template", cmd)
        self.assertNotIn("after_move:filepath", cmd)
        self.assertNotIn("--no-simulate", cmd)

    def test_preview_quotes_spaces(self):
        cmd = nd.command_preview("https://youtu.be/x",
                                 {"folder": "/tmp/a b"}, CFG)
        self.assertIn("'/tmp/a b'", cmd)


class LineFeeding(unittest.TestCase):

    def _state(self):
        import collections
        return {"percent": 0.0, "speed": "", "eta": "", "stage": "",
                "title": "", "files": [],
                "log": collections.deque(maxlen=50)}

    def test_prog_line_sets_percent_speed_eta(self):
        st = self._state()
        nd._feed_line(st, "PROG|1234|4321| 25.0%|1.2MiB/s|00:30")
        self.assertEqual(st["percent"], 25.0)
        self.assertEqual(st["speed"], "1.2MiB/s")
        self.assertEqual(st["eta"], "00:30")
        self.assertEqual(st["stage"], "⬇️ Скачивание")

    def test_percent_clamped(self):
        st = self._state()
        nd._feed_line(st, "PROG|1|1| 120.0%|x|y")
        self.assertEqual(st["percent"], 100.0)

    def test_printed_file_path_collected(self):
        st = self._state()
        path = os.path.join(tempfile.mkdtemp(), "Song.mp3")
        open(path, "w").close()
        self.addCleanup(lambda: os.unlink(path))
        nd._feed_line(st, path)
        self.assertEqual(st["files"], [path])

    def test_postprocessing_sets_stage(self):
        st = self._state()
        nd._feed_line(st, "[ExtractAudio] Destination: /tmp/a.mp3")
        self.assertIn("Обработка", st["stage"])

    def test_playlist_item_resets_percent(self):
        st = self._state()
        st["percent"] = 90.0
        nd._feed_line(st, "[download] Downloading item 3 of 10")
        self.assertEqual(st["percent"], 0.0)
        self.assertIn("Плейлист", st["stage"])

    def test_error_lines_kept_in_log(self):
        st = self._state()
        nd._feed_line(st, "ERROR: This video is unavailable")
        self.assertIn("ERROR", list(st["log"])[0])


class Runner(unittest.TestCase):

    def _fake_proc(self, lines, code=0):
        class P:
            def __init__(self):
                self.pid = 4242
                self.stdout = iter(lines)

            def poll(self):
                return code

            def wait(self, timeout=None):
                return code

            def terminate(self):
                pass

            def kill(self):
                pass
        return P()

    def test_successful_download_collects_files(self):
        path = os.path.join(tempfile.mkdtemp(), "V.mp4")
        open(path, "w").close()
        self.addCleanup(lambda: os.unlink(path))
        job_id, command = nd.start_download(
            "https://youtu.be/abc",
            {"mode": "video", "folder": os.path.dirname(path)})
        lines = ["[youtube] abc: Downloading webpage",
                 "Some Video Title",
                 "[download] Destination: %s.f137.mp4" % path,
                 "PROG|1|2| 50.0%|1MiB/s|00:01",
                 path, "[Merger] Merging formats"]
        with mock.patch.object(nd.subprocess, "Popen",
                               return_value=self._fake_proc(lines, 0)), \
                mock.patch.object(nd, "cfg_mod") as cm:
            cm.load_config.return_value = dict(CFG)
            nd._run_download(job_id, "https://youtu.be/abc", {"mode": "video"})
        state = nd.get_state(job_id)
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["files"], [path])
        self.assertEqual(state["title"], "Some Video Title")
        self.assertEqual(state["percent"], 100.0)

    def test_error_exit_sets_error_with_tail(self):
        job_id, _ = nd.start_download("https://youtu.be/err", {"mode": "video"})
        with mock.patch.object(nd.subprocess, "Popen",
                               return_value=self._fake_proc(
                                   ["ERROR: video unavailable"], 1)), \
                mock.patch.object(nd, "cfg_mod") as cm:
            cm.load_config.return_value = dict(CFG)
            nd._run_download(job_id, "https://youtu.be/err", {})
        state = nd.get_state(job_id)
        self.assertEqual(state["state"], "error")
        self.assertIn("video unavailable", state["error"])

    def test_cancel_terminates_the_process(self):
        job_id, _ = nd.start_download("https://youtu.be/c", {"mode": "video"})
        killed = []

        class P:
            pid = 7
            stdout = iter(["PROG|1|2| 10.0%|x|y"])
            poll = lambda self: None

            def terminate(self):
                killed.append("term")

            def wait(self, timeout=None):
                return -15

            def kill(self):
                killed.append("kill")

        with mock.patch.object(nd.os, "name", "posix"):
            # the runner is mid-stdout-loop: its proc is in the state
            nd._downloads[job_id]["proc"] = P()
            self.assertTrue(nd.cancel(job_id))
            self.assertEqual(killed, ["term"])
            # the runner sees the flag and reports «cancelled»
            with mock.patch.object(nd.subprocess, "Popen",
                                   return_value=P()), \
                    mock.patch.object(nd, "cfg_mod") as cm:
                cm.load_config.return_value = dict(CFG)
                nd._run_download(job_id, "https://youtu.be/c", {})
        self.assertEqual(nd.get_state(job_id)["state"], "cancelled")
        self.assertIn("Остановлено", nd.get_state(job_id)["error"])

    def test_taskkill_tree_on_windows(self):
        job_id, _ = nd.start_download("https://youtu.be/w", {"mode": "video"})
        calls = []

        class P:
            pid = 9
            stdout = iter([])
            poll = lambda self: None

            def wait(self, timeout=None):
                return 1

            def kill(self):
                pass

        with mock.patch.object(nd.os, "name", "nt"), \
                mock.patch.object(nd.subprocess, "run",
                                  side_effect=lambda *a, **k: calls.append(a[0])):
            nd._downloads[job_id]["proc"] = P()
            self.assertTrue(nd.cancel(job_id))
        self.assertEqual(calls[0][:4], ["taskkill", "/F", "/T", "/PID"])


class Endpoints(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        self.client = app_mod.app.test_client()

    def test_preview_endpoint(self):
        res = self.client.post("/api/native/preview",
                               json={"url": "https://youtu.be/x",
                                     "mode": "audio", "audio_format": "mp3"})
        self.assertEqual(res.status_code, 200)
        cmd = res.get_json()["command"]
        self.assertIn("-x", cmd)
        self.assertIn("--audio-format mp3", cmd)
        self.assertIn("https://youtu.be/x", cmd)

    def test_preview_bad_url_is_not_ok(self):
        res = self.client.post("/api/native/preview", json={"url": "junk"})
        self.assertFalse(res.get_json()["ok"])

    def test_download_refuses_junk_url(self):
        res = self.client.post("/api/native/download", json={"url": "junk"})
        self.assertEqual(res.status_code, 400)
        self.assertIn("Некорректная ссылка", res.get_json()["message"])

    def test_download_and_state_roundtrip(self):
        with mock.patch.object(self.app.native_dl, "cfg_mod") as cm:
            cm.load_config.return_value = dict(CFG)
            res = self.client.post("/api/native/download",
                                   json={"url": "https://youtu.be/ok",
                                         "mode": "video"})
        self.assertEqual(res.status_code, 200)
        job_id = res.get_json()["job_id"]
        self.assertTrue(job_id.startswith("nd"))
        cmd = res.get_json()["command"]
        self.assertIn("https://youtu.be/ok", cmd)
        res2 = self.client.get("/api/native/state?job_id=" + job_id)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.get_json()["url"], "https://youtu.be/ok")

    def test_state_404_and_cancel_404(self):
        self.assertEqual(self.client.get(
            "/api/native/state?job_id=nd999999").status_code, 404)
        self.assertEqual(self.client.post(
            "/api/native/cancel", json={"job_id": "nd999999"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
