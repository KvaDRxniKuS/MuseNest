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
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import status      # noqa: E402
from core import monitor     # noqa: E402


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

    def test_prefill_rebuilds_artist_groups_from_scan_markers(self):
        """0.5.84: history between «=== Scanning artist: X ===» markers
        belongs to X — the user's log box groups the PAST too, not only
        new lines."""
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        path = os.path.join(d, "tracker.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("2026-11-26 10:00:00,001 INFO Начинаю сканирование "
                    "библиотеки\n")
            f.write("2026-11-26 10:00:01,002 INFO Resolved artist by ID: "
                    "Altare (22516)\n")
            f.write("2026-11-26 10:00:02,003 INFO === Scanning artist: "
                    "Altare ===\n")
            f.write("2026-11-26 10:00:03,004 INFO Found 2 albums/singles\n")
            f.write("2026-11-26 10:01:00,005 INFO Downloaded (Zvuk): "
                    "Altare - Impulse\n")
            f.write("2026-11-26 10:02:00,006 INFO === Scanning artist: "
                    "Sickick ===\n")
            f.write("2026-11-26 10:03:00,007 INFO Downloaded (Zvuk): "
                    "Sickick - hello\n")
            f.write("2026-11-26 10:04:00,008 INFO Scan finished. "
                    "Downloaded: 2, Failed: 0\n")
            f.write("2026-11-26 10:05:00,009 INFO отдельная строка после "
                    "скана\n")
        status.prefill_log_tail(path)
        arts = [(l["message"], l["artist"]) for l in status.get_logs()]
        self.assertEqual(arts, [
            ("Начинаю сканирование библиотеки", ""),
            ("Resolved artist by ID: Altare (22516)", "Altare"),
            ("=== Scanning artist: Altare ===", "Altare"),
            ("Found 2 albums/singles", "Altare"),
            ("Downloaded (Zvuk): Altare - Impulse", "Altare"),
            ("=== Scanning artist: Sickick ===", "Sickick"),
            ("Downloaded (Zvuk): Sickick - hello", "Sickick"),
            ("Scan finished. Downloaded: 2, Failed: 0", ""),
            ("отдельная строка после скана", ""),
        ])

    def test_scan_artist_tags_the_context_from_its_first_line(self):
        """The resolution lines belong to the artist's group: the context
        is set from the CONFIGURED name at scan_artist entry and updated
        to the resolved name after."""
        seen = {}

        class FakeSrc:
            priority = ""
            def get_artist(self, _id):
                # runs BEFORE the resolved-name re-set: the entry name
                # must already be the active context
                seen["during_resolution"] = status.get_log_artist()
                return {"name": "Altare Real", "id": "22516"}
            def get_albums(self, *_a, **_k):
                return []

        calls = {"n": 0}
        def stop_after_albums():
            calls["n"] += 1
            return calls["n"] >= 3  # entry ok, resolution ok, stop after albums

        cfg = {"max_albums_per_artist": 5}
        with mock.patch.object(monitor, "_stopped",
                               side_effect=stop_after_albums):
            monitor.scan_artist(FakeSrc(),
                                {"spotify_id": "abc", "name": "Altare",
                                 "spotify_name": None}, cfg)
        self.assertEqual(seen["during_resolution"], "Altare",
                         "the entry name is the context from line one")
        self.assertEqual(status.get_log_artist(), "Altare Real",
                         "the resolved name replaces the entry name")


if __name__ == "__main__":
    unittest.main()
