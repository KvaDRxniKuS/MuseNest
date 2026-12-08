"""Console-window suppression (0.5.61).

Under pythonw, spawning a console-subsystem binary (netstat, taskkill, pip,
ffmpeg — ours or yt-dlp's internals) makes Windows open a NEW console for
the child: a black frame flashing for a split second on every update
restart/scan. suppress_console_windows() patches subprocess.Popen once so
every child of the process is created with CREATE_NO_WINDOW; explicit
creationflags (the updater's DETACHED_PROCESS helper) stay untouched.
"""
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import winproc  # noqa: E402


class SuppressConsoleWindows(unittest.TestCase):

    def setUp(self):
        self._patched = winproc._patched
        winproc._patched = False
        self._popen = subprocess.Popen

    def tearDown(self):
        subprocess.Popen = self._popen
        winproc._patched = self._patched

    def _apply(self):
        """suppress_console_windows() forced onto a non-nt host."""
        with mock.patch.object(winproc.os, "name", "nt"):
            return winproc.suppress_console_windows()

    def test_popen_gets_create_no_window_by_default(self):
        seen = {}

        def fake(*args, **kwargs):
            seen.update(kwargs)
            return mock.MagicMock()

        subprocess.Popen = fake
        self._apply()
        subprocess.Popen(["netstat", "-ano"])
        self.assertEqual(seen.get("creationflags"), winproc.CREATE_NO_WINDOW)

    def test_explicit_creationflags_are_left_alone(self):
        seen = {}

        def fake(*args, **kwargs):
            seen.update(kwargs)
            return "proc"

        subprocess.Popen = fake
        self._apply()
        DETACHED = 0x00000008 | 0x00000200   # DETACHED | NEW_PROCESS_GROUP
        subprocess.Popen(["python", "-c", "x"], creationflags=DETACHED)
        self.assertEqual(seen["creationflags"], DETACHED)

    def test_patch_propagates_to_run_and_call(self):
        # subprocess.run/call resolve Popen through the module globals at
        # CALL time — exactly how yt-dlp's internal ffmpeg calls pick the
        # patch up.
        seen = {}

        def fake(*args, **kwargs):
            seen.update(kwargs)
            m = mock.MagicMock()
            m.communicate.return_value = (b"", b"")
            m.__enter__.return_value = m   # run() uses Popen as a context
            m.returncode = 0
            return m

        subprocess.Popen = fake
        self._apply()
        subprocess.run(["ffmpeg", "-version"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE)
        self.assertEqual(seen.get("creationflags"), winproc.CREATE_NO_WINDOW)

    def test_idempotent(self):
        subprocess.Popen = mock.MagicMock()
        self.assertTrue(self._apply())
        wrapped = subprocess.Popen
        self.assertFalse(self._apply())
        self.assertIs(subprocess.Popen, wrapped)

    def test_noop_on_non_windows(self):
        self.assertFalse(winproc.suppress_console_windows())
        self.assertFalse(winproc._patched)

    def test_launcher_and_helper_cover_their_spawns(self):
        # start.py (self-contained launcher) inlines the patch before pip;
        # the update-restarter helper passes the flag to its inner spawn.
        src = open(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "start.py"), encoding="utf-8").read()
        self.assertIn("0x08000000", src)
        self.assertLess(src.index("0x08000000"),
                        src.index("def auto_update"),
                        "the patch must be in place before pip can run")
        from core import updater as upd
        import inspect
        helper_src = inspect.getsource(upd._spawn_windows_restarter)
        self.assertIn("creationflags=0x08000000", helper_src)


if __name__ == "__main__":
    unittest.main()
