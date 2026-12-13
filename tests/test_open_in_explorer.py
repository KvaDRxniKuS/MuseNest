"""Кнопки «Открыть папку артиста / файл» (0.5.73).

The client sends only an artist NAME or a track ID — the path is resolved
server-side (config rules for the artist folder, the newest DB row for the
file), verified to be inside the library root, and then opened in the OS
file manager: on Windows — Explorer (os.startfile / explorer /select),
elsewhere — xdg-open."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import db as db_mod  # noqa: E402


class OpenInExplorer(unittest.TestCase):

    def setUp(self):
        import app as app_mod
        self.app = app_mod
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.cfg = {"save_folder": self.dir}
        self.client = app_mod.app.test_client()

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    # ------------------------------------------------- artist folder

    def test_artist_folder_resolved_from_config_and_opened(self):
        os.makedirs(os.path.join(self.dir, "Rock", "Altare"))
        cfg = {"save_folder": self.dir,
               "artists": [{"name": "Altare", "genre_path": "Rock"}]}
        opened = []
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_os_open_folder",
                                  side_effect=lambda p: opened.append(p)):
            cm.load_config.side_effect = lambda: dict(cfg)
            res = self.client.post("/api/open_folder",
                                   json={"artist": "Altare"})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["ok"])
        self.assertEqual(opened, [os.path.join(self.dir, "Rock", "Altare")],
                         "genre categories are part of the physical path")

    def test_artist_folder_missing_is_a_404_message(self):
        with mock.patch.object(self.app, "cfg_mod") as cm:
            cm.load_config.side_effect = lambda: dict(self.cfg)
            res = self.client.post("/api/open_folder",
                                   json={"artist": "НетТакого"})
        self.assertEqual(res.status_code, 404)
        self.assertIn("Папка артиста не найдена", res.get_json()["message"])

    def test_traversal_name_cannot_escape_the_library(self):
        # the sanitizer strips path separators, so a hostile NAME can never
        # build a path outside save_folder — and the inside-save check is
        # the second belt anyway
        cfg = {"save_folder": self.dir}
        hostile = ".." + os.sep + "evil" + os.sep + "StillHere"
        resolved = self.app.monitor.artist_folder_path(cfg, hostile)
        self.assertTrue(
            self.app._inside_save(resolved, cfg),
            "the resolved path must stay inside save_folder: %s" % resolved)
        self.assertFalse(
            self.app._inside_save(os.path.join(self.dir, "..", "x"), cfg),
            "the library-root check refuses anything outside the root")
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_os_open_folder") as op:
            cm.load_config.side_effect = lambda: dict(cfg)
            res = self.client.post("/api/open_folder", json={"artist": hostile})
        self.assertEqual(res.status_code, 404)
        op.assert_not_called()

    def test_no_artist_is_a_400(self):
        res = self.client.post("/api/open_folder", json={})
        self.assertEqual(res.status_code, 400)

    # ---------------------------------------------------- track file

    def _add_row(self, path):
        db_mod.add_track("Altare", "Song", "sp-1", "yt-1", path, 0)

    def test_track_file_revealed_by_id(self):
        folder = os.path.join(self.dir, "Altare")
        os.makedirs(folder)
        path = os.path.join(folder, "Song.mp3")
        open(path, "w").close()
        self._add_row(path)
        revealed = []
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_os_reveal_file",
                                  side_effect=lambda p: revealed.append(p)):
            cm.load_config.side_effect = lambda: dict(self.cfg)
            res = self.client.post("/api/open_track", json={"track_id": "sp-1"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(revealed, [path])

    def test_track_without_file_on_disk_is_a_404_message(self):
        self._add_row(os.path.join(self.dir, "Gone.mp3"))
        with mock.patch.object(self.app, "cfg_mod") as cm:
            cm.load_config.side_effect = lambda: dict(self.cfg)
            res = self.client.post("/api/open_track", json={"track_id": "sp-1"})
        self.assertEqual(res.status_code, 404)
        self.assertIn("не найден", res.get_json()["message"])

    def test_db_path_outside_library_is_refused(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(outside, ignore_errors=True))
        path = os.path.join(outside, "Steal.mp3")
        open(path, "w").close()
        self._add_row(path)
        with mock.patch.object(self.app, "cfg_mod") as cm, \
                mock.patch.object(self.app, "_os_reveal_file") as rv:
            cm.load_config.side_effect = lambda: dict(self.cfg)
            res = self.client.post("/api/open_track", json={"track_id": "sp-1"})
        self.assertEqual(res.status_code, 400)
        rv.assert_not_called()

    # ---------------------------------------------- OS-level openers

    def test_windows_folder_uses_startfile(self):
        calls = []
        fake = self.app
        with mock.patch.object(fake, "_IS_WINDOWS", True), \
                mock.patch("os.startfile",
                           side_effect=lambda p: calls.append(p),
                           create=True):
            fake._os_open_folder(os.path.join(self.dir, "x"))
        self.assertEqual(calls, [os.path.join(self.dir, "x")])

    def test_windows_file_uses_explorer_select(self):
        spawned = []
        with mock.patch.object(self.app, "_IS_WINDOWS", True), \
                mock.patch.object(self.app.subprocess, "Popen",
                                  side_effect=lambda *a, **k: spawned.append(a)):
            self.app._os_reveal_file(os.path.join(self.dir, "a", "b.mp3"))
        self.assertEqual(spawned[0][0],
                         ["explorer", "/select,",
                          os.path.normpath(os.path.join(self.dir, "a", "b.mp3"))])

    def test_posix_uses_xdg_open(self):
        spawned = []
        with mock.patch.object(self.app, "_IS_WINDOWS", False), \
                mock.patch.object(self.app.subprocess, "Popen",
                                  side_effect=lambda *a, **k: spawned.append(a)):
            self.app._os_open_folder(self.dir)
            self.app._os_reveal_file(os.path.join(self.dir, "f.mp3"))
        self.assertEqual(spawned[0][0], ["xdg-open", self.dir])
        self.assertEqual(spawned[1][0], ["xdg-open", self.dir],
                         "no Explorer off Windows — open the containing folder")


if __name__ == "__main__":
    unittest.main()
