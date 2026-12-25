"""История логов + группировка по артистам (0.5.82).

«логи перестали вестись по истории, + пусть в логах артисты
группируются»: буфер в памяти умирал с процессом (после рестарта —
пустой бокс), tracker.log в интерфейсе не читался вовсе; строка лога
не несла артиста, поэтому группировать было нечем.
"""
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import status  # noqa: E402


class LogHistory(unittest.TestCase):

    def setUp(self):
        status._log_buffer.clear()
        self.addCleanup(status._log_buffer.clear)

    def test_buffer_keeps_5000_lines(self):
        self.assertEqual(status._log_buffer.maxlen, 5000,
                         "1000 was too small — the box forgot its own "
                         "beginning during big scans")
        for i in range(6000):
            status.log.info("line %d", i)
        self.assertEqual(len(status.get_logs()), 5000)
        self.assertIn("line 1000", status.get_logs()[0]["message"],
                      "the oldest KEPT line survives (1000..5999)")
        self.assertIn("line 5999", status.get_logs()[-1]["message"])

    def test_lines_stamp_the_current_artist(self):
        status.set_log_artist("Altare")
        status.log.info("Downloading: Impulse")
        status.set_log_artist("")
        status.log.info("Scan finished. Downloaded: 1, Failed: 0")
        logs = status.get_logs()
        self.assertEqual(logs[-2]["artist"], "Altare")
        self.assertEqual(logs[-1]["artist"], "",
                         "summary lines have no artist — group ends")

    def test_artist_context_is_thread_local(self):
        status.set_log_artist("Main thread artist")
        seen = {}

        def worker():
            status.log.info("logged from another thread")
            seen["artist"] = status.get_logs()[-1]["artist"]

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(seen["artist"], "",
                         "parallel workers must not steal each other's artist")

    def test_prefill_seeds_history_from_tracker_log(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        path = os.path.join(d, "tracker.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("2026-11-26 10:00:00,001 INFO MuseNest v0.5.81 запущен\n")
            f.write("2026-11-26 10:05:12,777 WARNING Zvuk failed for "
                    "Altare - Impulse\n")
            f.write("не-строка лога\n")
        n = status.prefill_log_tail(path)
        self.assertEqual(n, 2, "only well-formed file lines are history")
        logs = status.get_logs()
        self.assertEqual(logs[0]["ts"], "11.26 10:00:00",
                         "history lines carry the date")
        self.assertEqual(logs[1]["level"], "WARNING")
        self.assertIn("Altare - Impulse", logs[1]["message"])
        self.assertTrue(all(l["artist"] == "" for l in logs),
                        "prefilled history has no artist tag (thread "
                        "context is gone) — renders without headers")

    def test_prefill_survives_a_missing_file(self):
        self.assertEqual(status.prefill_log_tail(
            tempfile.mkdtemp() + os.sep + "nope.log"), 0)


if __name__ == "__main__":
    unittest.main()
