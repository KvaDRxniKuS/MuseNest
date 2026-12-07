"""Дерево библиотеки не показывает один трек дважды у одного артиста.

sync_artist_to_library builds the UI tree from the source's albums; two
releases sharing the same songs («Wretched and Divine» / «…: Ultimate
Edition») used to list the same track twice — full albums win over singles,
otherwise the source order decides.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import library as lib_mod  # noqa: E402
from core import config as cfg_mod  # noqa: E402


class _FakeSource:
    priority = "zvuk"

    def __init__(self):
        self.albums = [
            {"id": "alb-1", "name": "Wretched and Divine",
             "album_type": "album"},
            {"id": "alb-2", "name": "Wretched and Divine: Ultimate Edition",
             "album_type": "album"},
        ]
        self.tracks = {
            "alb-1": [{"id": "t-1", "name": "Wretched and Divine"}],
            "alb-2": [{"id": "t-2", "name": "Wretched and Divine"},
                      {"id": "t-3", "name": "Shadows"}],
        }

    def get_album_tracks(self, album_id, *a, **k):
        return list(self.tracks.get(album_id, []))


class TreeDeduplicatesNames(unittest.TestCase):

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod.save_library({"artists": []})
        # load_library() filters artists against the real config.json;
        # tests must not touch it.
        self._load_cfg = cfg_mod.load_config

        def _fake_cfg():
            return {"artists": [{"name": "The Story So Far"},
                                {"name": "Артист"}]}
        self.cfg_patcher = mock.patch.object(cfg_mod, "load_config",
                                             side_effect=_fake_cfg)
        self.cfg_patcher.start()
        self.addCleanup(self.cfg_patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path

    def test_a_track_appears_once_per_artist(self):
        lib_mod.sync_artist_to_library(
            "The Story So Far", "z-art", _FakeSource().albums, _FakeSource(),
            {"artists": [{"name": "The Story So Far"}]})

        lib = lib_mod.load_library()
        artist = lib["artists"][0]
        per_name = {}
        for alb in artist["albums"]:
            for trk in alb["tracks"]:
                per_name.setdefault(trk["name"].lower(), []).append(
                    alb["name"])
        self.assertEqual(sorted(per_name.keys()),
                         ["shadows", "wretched and divine"])
        self.assertEqual(len(per_name["wretched and divine"]), 1,
                         "the same song in two releases shows once")

    def test_the_full_album_wins_over_the_single(self):
        src = _FakeSource()
        src.albums = [{"id": "alb-2", "album_type": "album",
                       "name": "Ultimate Edition"},
                      {"id": "alb-1", "album_type": "single",
                       "name": "Single"}]
        src.tracks = {"alb-2": [{"id": "t-2", "name": "Song"}],
                      "alb-1": [{"id": "t-1", "name": "Song"}]}

        lib_mod.sync_artist_to_library(
            "Артист", "z-art", src.albums, src,
            {"artists": [{"name": "Артист"}]})

        artist = lib_mod.load_library()["artists"][0]
        holders = [alb["name"] for alb in artist["albums"]
                   for t in alb["tracks"] if t["name"] == "Song"]
        self.assertEqual(holders, ["Ultimate Edition"],
                         "the full album keeps the track, the single loses it")


if __name__ == "__main__":
    unittest.main()
