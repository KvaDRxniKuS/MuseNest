"""Авторестарт скана после «Сверить файлы» (0.5.72, restored).

«Сверить файлы» двигает и удаляет файлы — раньше при работающем скане
эндпоинт отвечал 409 «Scan already running», и сверку нельзя было запустить
весь скан подряд. Теперь скан приостанавливается (stop_requested), сверка
дожидается остановки и делает свою работу, а ПОСЛЕ сверки скан возобновляется
сам — если он был запущен до неё."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import status  # noqa: E402


class FakeTime:
    """time stub: sleep flips the scan off, like a real stop would."""
    t = 1000.0

    @staticmethod
    def sleep(_s):
        FakeTime.t += 0.2
        status.status["running"] = False

    @staticmethod
    def time():
        return FakeTime.t


class FilesCheckRescan(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        status.status["running"] = False
        status.status["stop_requested"] = False

    def tearDown(self):
        status.status["running"] = False
        status.status["stop_requested"] = False

    def test_running_scan_is_stopped_and_job_resumes_it(self):
        status.status["running"] = True
        submitted = {}

        def fake_submit(kind, name, fn):
            submitted["kind"], submitted["fn"] = kind, fn
            return "job-1"

        with mock.patch.object(self.app, "jobs_mod") as jm, \
                mock.patch.object(self.app, "time", FakeTime):
            jm.submit.side_effect = fake_submit
            res = self.app.app.test_client().post("/api/library/check")

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["ok"])
        self.assertEqual(submitted["kind"], "files")
        self.assertTrue(status.status["stop_requested"],
                        "the running scan must be asked to stop")
        self.assertFalse(status.status["running"],
                         "the endpoint waits until the scan actually stops")

    def test_idle_check_does_not_schedule_a_resume(self):
        submitted = {}

        def fake_submit(kind, name, fn):
            submitted["kind"], submitted["fn"] = kind, fn
            return "job-2"

        with mock.patch.object(self.app, "jobs_mod") as jm:
            jm.submit.side_effect = fake_submit
            res = self.app.app.test_client().post("/api/library/check")

        self.assertEqual(res.status_code, 200)
        self.assertFalse(status.status["stop_requested"],
                         "nothing to stop when no scan runs")

        spawned = []
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_spawn_scan_thread",
                                  side_effect=lambda c: spawned.append(c)):
            cm.load_config.return_value = {"download_threads": 2}
            submitted["fn"]()

        self.assertEqual(spawned, [],
                         "no scan was running before — no auto-restart")

    def test_check_resumes_the_scan_that_was_running(self):
        submitted = {}

        def fake_submit(kind, name, fn):
            submitted["kind"], submitted["fn"] = kind, fn
            return "job-3"

        with mock.patch.object(self.app, "jobs_mod") as jm:
            jm.submit.side_effect = fake_submit
            self.app.app.test_client().post("/api/library/check")  # idle call

        # simulate: the endpoint saw a running scan (resume_scan=True path)
        spawned = []
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_spawn_scan_thread",
                                  side_effect=lambda c: spawned.append(c)), \
                mock.patch.object(self.app.lib_mod,
                                  "reconcile_artists_files"), \
                mock.patch.object(self.app.lib_mod,
                                  "repair_library_files",
                                  return_value={"verified_ok": 3}), \
                mock.patch.object(self.app.lib_mod, "check_library_files"):
            cm.load_config.return_value = {"download_threads": 2}
            self.app._background_files_check(resume_scan=True)()

        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0], {"download_threads": 2},
                         "the scan resumes on the CURRENT config")

    def test_resume_skipped_when_a_scan_already_reruns(self):
        # the post-update boot scan beat us to it — do not spawn a second one
        status.status["running"] = True
        fn = self.app._background_files_check(resume_scan=True)
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_spawn_scan_thread") as sp, \
                mock.patch.object(self.app.lib_mod,
                                  "reconcile_artists_files"), \
                mock.patch.object(self.app.lib_mod,
                                  "repair_library_files", return_value={}), \
                mock.patch.object(self.app.lib_mod, "check_library_files"):
            cm.load_config.return_value = {}
            fn()
        sp.assert_not_called()

    def test_spawn_scan_thread_targets_run_scan(self):
        spawned = {}

        class Rec:
            def __init__(self, target=None, args=(), daemon=False):
                spawned["target"], spawned["args"] = target, args

            def start(self):
                pass

        with mock.patch.object(self.app.threading, "Thread", Rec):
            self.app._spawn_scan_thread({"download_threads": 4})
        self.assertIs(spawned["target"], self.app.monitor.run_scan)
        self.assertEqual(spawned["args"], ({"download_threads": 4},))


if __name__ == "__main__":
    unittest.main()
