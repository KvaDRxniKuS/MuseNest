"""«Попытка форс-загрузки завершается ошибкой мол скан уже идет» (0.5.70).

A force-download used to be refused with 409 «Scan already running» for the
whole minutes-long auto-scan window — although a force job is safe during a
scan: downloads share the pacing router, tree/DB writes are locked. The
endpoint no longer refuses; force thread labels go to ids 100+ so they
never clobber the scan's own worker states."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor  # noqa: E402
from core import status  # noqa: E402
from core import config as cfg_mod  # noqa: E402
from core import library as lib_mod  # noqa: E402


class ForceDuringScan(unittest.TestCase):

    def setUp(self):
        status.status["running"] = False
        self._restore = status.status.get("running")

    def tearDown(self):
        status.status["running"] = self._restore

    def test_endpoint_allows_force_while_scan_runs(self):
        import app as app_mod
        task = {"artist": "Артист", "album": "Album", "track_name": "Song",
                "track_id": "t-1", "duration_ms": 0}
        with mock.patch.object(lib_mod, "collect_download_tasks",
                               return_value=[task]), \
                mock.patch.object(monitor, "force_download_tracks",
                                  return_value=[{"ok": True}]) as fd, \
                mock.patch.object(cfg_mod, "load_config",
                                  return_value={"download_threads": 1}):
            status.status["running"] = True
            res = app_mod.app.test_client().post(
                "/api/force_download", json={"artist": "Артист"})

        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["job_id"])

    def test_force_workers_do_not_clobber_scan_thread_states(self):
        # default base 100: a scan owns 1..N, force labels land on 100+
        seen = {}

        def fake_force(tm, cfg, worker_id):
            seen[tm["track_name"]] = worker_id
            return {"ok": True}

        tasks = [{"artist": "A", "album": "Al", "track_name": "T%d" % i,
                  "track_id": "t-%d" % i, "duration_ms": 0} for i in range(4)]
        with mock.patch.object(monitor, "_force_one",
                               side_effect=fake_force):
            res = monitor.force_download_tracks(
                tasks, {"download_threads": 4})

        self.assertEqual(len(res), 4)
        self.assertTrue(seen)
        for wid in seen.values():
            self.assertGreaterEqual(wid, 100,
                                    "force worker ids must not collide with "
                                    "the scan's 1..N: %s" % seen)

    def test_scan_stage_is_not_clobbered_by_force(self):
        # while a scan runs, force tasks leave the global stage line alone
        status.status["running"] = True
        status.status["current_stage"] = "Скачивание: скан — альбом"
        with mock.patch.object(monitor, "_force_one",
                               return_value={"ok": True}):
            monitor._run_force_task(
                {"artist": "A", "track_name": "T", "album": "Al"}, {}, 100)

        self.assertEqual(status.status["current_stage"],
                         "Скачивание: скан — альбом")

        # no scan: force owns the stage line as before
        status.status["running"] = False
        with mock.patch.object(monitor, "_force_one",
                               return_value={"ok": True}):
            monitor._run_force_task(
                {"artist": "A", "track_name": "T", "album": "Al"}, {}, 100)
        self.assertIn("Форс-загрузка", status.status["current_stage"])


if __name__ == "__main__":
    unittest.main()
