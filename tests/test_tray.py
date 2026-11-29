"""Tray mode: optional, graceful, and wired for Windows.

Headless hosts (CI sandbox) and machines without pystray keep the plain
console behaviour; on Windows the app attaches a tray icon whose menu opens
the dispatcher and stops the process.
"""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import tray as tray_mod  # noqa: E402


class _FakePILImage:
    @staticmethod
    def new(*a, **k):
        return object()


class _FakePILDraw:
    @staticmethod
    def Draw(*a, **k):
        return types.SimpleNamespace(
            ellipse=lambda *a, **k: None,
            polygon=lambda *a, **k: None,
        )


def _install_fake_pystray(captured):
    mod = types.ModuleType("pystray")

    class _Icon:
        def __init__(self, name, image, title=None, menu=None):
            captured["icon"] = self
            captured["name"] = name
            captured["title"] = title
            captured["menu"] = menu

        def run_detached(self):
            captured["detached"] = True

    class _Menu:
        def __init__(self, *items):
            captured["items"] = items

    class _MenuItem:
        def __init__(self, text, action, default=False):
            self.text = text
            self.action = action
            self.default = default

    mod.Icon = _Icon
    mod.Menu = _Menu
    mod.MenuItem = _MenuItem
    return mock.patch.dict(sys.modules, {"pystray": mod})


class TrayMode(unittest.TestCase):

    def setUp(self):
        self._saved = (tray_mod._HAS_DEPS,)
        tray_mod._HAS_DEPS = None
        self.captured = {}

    def tearDown(self):
        tray_mod._HAS_DEPS = self._saved[0]

    def test_a_headless_host_degrades_gracefully(self):
        # The sandbox has no X display: pystray import raises — that state
        # must read as "unavailable", never crash the app.
        with mock.patch.dict(sys.modules, {"pystray": None}):
            self.assertFalse(tray_mod.available())
        self.assertFalse(tray_mod.start(5000, on_exit=lambda: None))

    def test_the_icon_is_attached_detached_with_a_menu(self):
        with _install_fake_pystray(self.captured), \
             mock.patch.dict(sys.modules,
                             {"PIL": types.SimpleNamespace(
                                 Image=_FakePILImage, ImageDraw=_FakePILDraw)},
                             clear=False):
            self.assertTrue(tray_mod.start(5000, on_exit=lambda: None))

        self.assertTrue(self.captured["detached"],
                        "the tray runs on its own thread; Flask keeps the main one")
        self.assertIn("127.0.0.1:5000", self.captured["title"])
        texts = [i.text for i in self.captured["items"]]
        self.assertEqual(texts, ["Открыть MuseNest", "Выход"])
        self.assertTrue(self.captured["items"][0].default,
                        "a plain left-click opens the dispatcher")

    def test_the_exit_item_stops_the_icon_and_calls_on_exit(self):
        with _install_fake_pystray(self.captured), \
             mock.patch.dict(sys.modules,
                             {"PIL": types.SimpleNamespace(
                                 Image=_FakePILImage, ImageDraw=_FakePILDraw)},
                             clear=False):
            tray_mod.start(5000, on_exit=lambda: None)

        quit_item = self.captured["items"][1]
        stopped = []
        icon = mock.MagicMock()
        icon.stop.side_effect = lambda: stopped.append(True)
        with mock.patch.object(tray_mod.os, "_exit",
                               lambda *a: stopped.append("exit")), \
             mock.patch.object(tray_mod.threading, "Timer",
                               lambda delay, fn, **k:
                               types.SimpleNamespace(start=fn)):
            quit_item.action(icon, quit_item)

        self.assertIn(True, stopped)
        self.assertIn("exit", stopped)
        self.assertEqual(
            tray_mod.status.status.get("stop_requested"), True,
            "download threads see the stop request during the grace window")

    def test_the_open_item_opens_the_dispatcher(self):
        with _install_fake_pystray(self.captured), \
             mock.patch.dict(sys.modules,
                             {"PIL": types.SimpleNamespace(
                                 Image=_FakePILImage, ImageDraw=_FakePILDraw)},
                             clear=False):
            tray_mod.start(5066, on_exit=lambda: None)

        opened = []
        open_item = self.captured["items"][0]
        with mock.patch("webbrowser.open",
                        lambda url: opened.append(url)):
            open_item.action(None, open_item)

        self.assertEqual(opened, ["http://127.0.0.1:5066/"])

    def test_app_wires_the_tray_on_windows_only(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "app.py"), encoding="utf-8").read()

        self.assertIn('if os.name == "nt":', src)
        self.assertIn("tray_mod.start(port", src,
                      "app.py must attach the tray in its main() path")
        self.assertIn("os._exit(0)", src)
        self.assertNotIn("webbrowser", src,
                         "the app must NOT open the site by itself: the tray "
                         "click is the summoner")


class Autostart(unittest.TestCase):
    """«Запуск при старте системы»: a hidden-run VBS in the user's Startup
    folder launches run.bat (which starts pythonw)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.dir})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def test_enable_writes_a_hidden_launcher_into_the_startup_folder(self):
        self.assertFalse(tray_mod.autostart_enabled())

        self.assertTrue(tray_mod.autostart_enable())

        self.assertTrue(tray_mod.autostart_enabled())
        content = open(tray_mod._vbs_path(), encoding="utf-8").read()
        self.assertIn("WScript.Shell", content)
        self.assertIn("run.bat", content,
                      "the launcher reuses run.bat (deps check + pythonw)")
        self.assertTrue(content.strip().endswith(", 0, False"),
                        "window style 0: the logon run is fully hidden")

    def test_disable_removes_the_launcher(self):
        tray_mod.autostart_enable()

        self.assertTrue(tray_mod.autostart_disable())
        self.assertFalse(tray_mod.autostart_enabled())
        self.assertFalse(tray_mod.autostart_disable(),
                         "disabling twice stays graceful")

    def test_the_menu_item_exists_on_windows_only(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "core", "tray.py"),
            encoding="utf-8").read()

        self.assertIn('"Запуск при старте системы"', src)
        self.assertIn('checked=lambda item: autostart_enabled()', src,
                      "the item shows its state as a checkmark")


if __name__ == "__main__":
    unittest.main()
