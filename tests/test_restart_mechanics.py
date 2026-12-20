"""Self-update restart must actually swap the running code on Windows.

os.execv under pythonw (GUI-subsystem) behaves as spawn-and-continue: the
OLD process kept port 5000, the fresh instance died with «Address already
in use», and the app kept running the OLD code (the stuck 0.5.45 badge).
The restart now removes the tray icon, spawns a detached helper that
re-launches start.py after the port frees, and exits this process.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import updater as upd  # noqa: E402
from core import tray as tray_mod  # noqa: E402


class WindowsRestarter(unittest.TestCase):

    def setUp(self):
        self._here = upd.HERE
        upd.HERE = tempfile.mkdtemp()
        self._nt = os.name
        os.name = "nt"

    def tearDown(self):
        shutil.rmtree(upd.HERE, ignore_errors=True)
        upd.HERE = self._here
        os.name = self._nt

    def test_helper_waits_then_launches_start_py(self):
        spawned = []
        with mock.patch("subprocess.Popen",
                               side_effect=lambda *a, **k:
                               spawned.append((a, k))):
            upd._spawn_windows_restarter()
        self.assertEqual(len(spawned), 1)
        args, kwargs = spawned[0]
        cmd = args[0]
        self.assertIn("-c", cmd[1:3])
        helper = cmd[2]
        self.assertIn("time.sleep(3)", helper)
        self.assertIn("'start.py'", helper)
        self.assertIn(upd.HERE, helper)
        self.assertIn("creationflags", kwargs,
                      "DETACHED_PROCESS is passed through — no console flash")

    def test_restart_removes_the_tray_icon_before_exit(self):
        exited = []
        spawned = []

        def _fake_exit(code):
            exited.append(code)
            raise SystemExit(code)

        with mock.patch.object(tray_mod, "stop") as tstop, \
             mock.patch("subprocess.Popen",
                               side_effect=lambda *a, **k:
                               spawned.append(1)), \
             mock.patch.object(upd.os, "_exit", side_effect=_fake_exit), \
             mock.patch.object(upd.os, "execv",
                               side_effect=lambda *a: exited.append("execv")):
            try:
                upd.restart_now()
            except SystemExit:
                pass
        tstop.assert_called_once()
        self.assertEqual(exited, [0],
                         "the process exits so the port is released")
        self.assertNotIn("execv", exited,
                         "on Windows the restart must NOT execv (pythonw quirk)")
        self.assertEqual(len(spawned), 1)


class TrayStop(unittest.TestCase):

    def test_stop_without_an_icon_is_a_noop(self):
        tray_mod._ICON = None
        tray_mod.stop()   # must not raise
        self.assertIsNone(tray_mod._ICON)

    def test_stop_stops_and_forgets_the_icon(self):
        stopped = []
        fake = mock.Mock()
        fake.stop.side_effect = lambda: stopped.append(1)
        tray_mod._ICON = fake

        tray_mod.stop()

        self.assertEqual(stopped, [1])
        self.assertIsNone(tray_mod._ICON, "the icon is forgotten")
        tray_mod._ICON = None

    def test_start_remembers_the_icon(self):
        class _FakePystrayModule:
            class Icon:
                def __init__(self, *a, **k):
                    self.stopped = False

                def run_detached(self):
                    pass

            class MenuItem:
                def __init__(self, *a, **k):
                    pass

            class Menu:
                def __init__(self, *a, **k):
                    pass

        with mock.patch.dict(sys.modules, {"pystray": _FakePystrayModule(),
                                           "PIL": mock.MagicMock()}), \
             mock.patch.object(tray_mod, "available", return_value=True), \
             mock.patch.object(tray_mod, "_icon_image",
                               return_value=object()):
            self.assertTrue(tray_mod.start(5066, on_exit=lambda: None))

        self.assertIsNotNone(tray_mod._ICON,
                             "stop() must have a live icon to remove")

        stopped = []
        tray_mod._ICON.stop = lambda: stopped.append(1)
        tray_mod.stop()
        self.assertEqual(stopped, [1])
        self.assertIsNone(tray_mod._ICON)
