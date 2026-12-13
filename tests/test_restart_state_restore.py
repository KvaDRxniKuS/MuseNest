"""Бэджи статуса и воркеров переживают рестарт приложения (0.5.71, restored).

After an app restart (e.g. the auto-update restart) the status line and the
worker badge box went BLANK until the next scan — the auto-update restart
left the UI looking dead for hours. The last known pre-restart state is now
restored on boot: worker slots from the config's download_threads, the
downloaded/failed counters + last_scan from the last «Scan finished» line
in tracker.log, and an honest «до рестарта» stage line."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import status  # noqa: E402


LOG = """2026-12-11 10:00:00,101 INFO MuseNest v0.5.68 запущен
2026-12-11 10:00:05,000 INFO ⏹ Запрошена принудительная остановка...
2026-12-11 11:30:00,900 INFO Scan finished. Downloaded: 5, Failed: 1
2026-12-13 20:45:10,797 INFO Форс-загрузка A — T: ок
2026-12-13 20:45:25,505 INFO MuseNest v0.5.70 запущен
"""


class RestoreLastState(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        self._reset()

    def tearDown(self):
        self._reset()

    def _reset(self):
        """Undo whatever a boot-time restore (import) or a previous test
        left in the shared status dict."""
        status.status["running"] = False
        status.status["threads_info"] = {}
        status.status["downloaded"] = 0
        status.status["failed"] = 0
        status.status["last_scan"] = None
        status.status["current_stage"] = "Ожидание"

    def _call(self, log_path, cfg=None):
        return self.app._restore_last_state(log_path=log_path, cfg=cfg)

    def test_counters_stage_and_last_scan_restored_from_log(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False,
                                        encoding="utf-8")
        f.write(LOG)
        f.close()
        self.addCleanup(lambda: os.unlink(f.name))
        self._call(f.name, cfg={"download_threads": 3})

        self.assertEqual(status.status["downloaded"], 5)
        self.assertEqual(status.status["failed"], 1)
        self.assertEqual(status.status["last_scan"], "2026-12-11T11:30:00")
        self.assertIn("Завершено (до рестарта)", status.status["current_stage"])
        self.assertEqual(sorted(status.status["threads_info"]), ["1", "2", "3"],
                         "one idle badge per configured worker slot")
        self.assertEqual(status.status["threads_info"]["1"],
                         {"state": "idle", "task": "✅ Готово",
                          "progress": None})

    def test_stop_after_last_finish_shows_stopped(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False,
                                        encoding="utf-8")
        f.write(LOG + "2026-12-11 12:00:00,000 INFO "
                      "⏹ Запрошена принудительная остановка...\n")
        f.close()
        self.addCleanup(lambda: os.unlink(f.name))
        self._call(f.name, cfg={"download_threads": 1})
        self.assertIn("Остановлено (до рестарта)", status.status["current_stage"])
        self.assertEqual(status.status["downloaded"], 5,
                         "counters still come from the last finished scan")

    def test_missing_log_leaves_defaults_and_does_not_raise(self):
        self._call(os.path.join(tempfile.mkdtemp(), "absent.log"),
                   cfg={"download_threads": 2})
        self.assertEqual(status.status["downloaded"], 0)
        self.assertEqual(status.status["current_stage"], "Ожидание")

    def test_running_scan_is_never_touched(self):
        status.status["running"] = True
        status.status["downloaded"] = 99
        self._call(os.path.join(tempfile.mkdtemp(), "absent.log"), cfg={})
        self.assertEqual(status.status["downloaded"], 99,
                         "a live scan owns its counters — restore must bail")

    def test_worker_slots_default_to_four_without_config(self):
        self._call(os.path.join(tempfile.mkdtemp(), "absent.log"), cfg={})
        self.assertEqual(sorted(status.status["threads_info"]),
                         ["1", "2", "3", "4"])


if __name__ == "__main__":
    unittest.main()
