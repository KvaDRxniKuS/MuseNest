"""«Перезапустить» в меню иконки трея (0.5.76).

The tray menu gains a restart item that runs the SAME restart the
auto-update uses: the tray icon is removed cleanly, a detached helper
re-launches start.py on Windows (execv is forbidden there — the pythonw
quirk), posix execv. The pystray import fails on headless hosts, so the
menu contract is tested against a stub module — what is asserted is OUR
item list and the wiring of its actions."""
import os
import sys
import unittest
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import tray as tray_mod      # noqa: E402
from core import updater as upd_mod    # noqa: E402


class _StubPystray:
    """Just enough of pystray for tray.start(): record OUR menu items."""

    def __init__(self):
        self.menus = []
        outer = self

        class MenuItem:
            def __init__(self, text, action, default=None, checked=None):
                self.text = text
                self.action = action
                self.default = default
                self.checked = checked

        class Menu:
            def __init__(self, *items):
                self.items = list(items)
                outer.menus.append(self)

        class Icon:
            def __init__(self, name=None, icon=None, title=None, menu=None):
                self.name, self.icon = name, icon
                self.title, self.menu = title, menu

            def run_detached(self):
                pass

            def stop(self):
                pass

        self.MenuItem = MenuItem
        self.Menu = Menu
        self.Icon = Icon

    def labels(self):
        out = []
        for menu in self.menus:
            out = [i.text for i in menu.items]
        return out


class TrayMenuRestart(unittest.TestCase):

    def setUp(self):
        self.stub = _StubPystray()
        self._patcher = mock.patch.dict(sys.modules, {"pystray": self.stub})
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        with mock.patch.object(tray_mod, "available", return_value=True), \
                mock.patch.object(tray_mod, "_icon_image"):
            self.assertTrue(tray_mod.start(5000))

    def test_menu_contains_restart_between_open_and_quit(self):
        labels = self.stub.labels()
        self.assertIn("Перезапустить", labels)
        self.assertEqual(labels[-1], "Выход",
                         "Выход stays last")
        self.assertGreater(labels.index("Перезапустить"),
                           labels.index("Открыть MuseNest"))

    def test_windows_menu_keeps_autostart_then_restart(self):
        with mock.patch.object(tray_mod.os, "name", "nt"):
            with mock.patch.object(tray_mod, "available",
                                   return_value=True), \
                    mock.patch.object(tray_mod, "_icon_image"):
                self.assertTrue(tray_mod.start(5001))
        labels = self.stub.labels()
        self.assertEqual(
            labels, ["Открыть MuseNest", "Запуск при старте системы",
                     "Перезапустить", "Выход"])

    def test_restart_menu_action_runs_the_update_restart(self):
        # the «Перезапустить» action is wired to updater.restart_now —
        # the auto-update flow itself (icon removal → helper → exit)
        item = next(i for i in self.stub.menus[-1].items
                    if i.text == "Перезапустить")
        with mock.patch.object(upd_mod, "restart_now") as rn:
            item.action(None, None)
        rn.assert_called_once()

    def test_restart_from_tray_delegates_to_updater(self):
        with mock.patch.object(upd_mod, "restart_now") as rn:
            self.assertTrue(tray_mod.restart_from_tray())
        rn.assert_called_once()

    def test_restart_failure_is_reported_not_raised(self):
        with mock.patch.object(upd_mod, "restart_now",
                               side_effect=RuntimeError("boom")):
            self.assertFalse(tray_mod.restart_from_tray())


class RestartNowContract(unittest.TestCase):

    """restart_now (renamed _restart) keeps the old restart guarantees."""

    def test_posix_restart_execs_start_py(self):
        self._nt = os.name
        self._here = upd_mod.HERE
        upd_mod.HERE = "/tmp/musenest"
        os.name = "posix"
        try:
            with mock.patch.object(tray_mod, "stop") as tstop, \
                    mock.patch.object(upd_mod.os, "execv") as ex:
                upd_mod.restart_now()
        finally:
            os.name = self._nt
            upd_mod.HERE = self._here
        tstop.assert_called_once()
        ex.assert_called_once()
        self.assertIn("start.py", ex.call_args.args[1][1])

    def test_windows_restart_never_execv(self):
        self._nt = os.name
        self._here = upd_mod.HERE
        upd_mod.HERE = "/tmp/musenest"
        os.name = "nt"
        exited = []
        try:
            with mock.patch.object(tray_mod, "stop") as tstop, \
                    mock.patch.object(upd_mod, "_spawn_windows_restarter"), \
                    mock.patch.object(upd_mod.os, "_exit",
                                      side_effect=lambda c: exited.append(c)), \
                    mock.patch.object(upd_mod.os, "execv"):
                upd_mod.restart_now()
        finally:
            os.name = self._nt
            upd_mod.HERE = self._here
        tstop.assert_called_once()
        self.assertEqual(exited, [0])


if __name__ == "__main__":
    unittest.main()
