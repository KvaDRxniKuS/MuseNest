"""Стоп-листы проверяются ДО поиска и скачивания.

The reported case: «ARMAS BRANCAS», «ARMAS BRANCAS (SLOWED)», «ARMAS
BRANCAS (SUPER SLOWED)», «ALTURA (SUPER SLOWED)» all went to Zvuk download
threads — the Zvuk branch ran BEFORE the stop-list check, so variants the
blacklist would refuse were downloaded anyway. Now the filters run at track
COLLECTION (before any thread starts) and the Zvuk branch sits behind the
filter too.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor as mon  # noqa: E402
from core import db as db_mod  # noqa: E402
from core import library as lib_mod  # noqa: E402
from core import config as cfg_mod  # noqa: E402


class _FakeSource:
    priority = "zvuk"

    def __init__(self, tracks):
        self.albums = [{"id": "alb-1", "name": "alb", "album_type": "album"}]
        self._tracks = tracks

    def get_artist(self, artist_id):
        return {"id": artist_id, "name": "Airfox"}

    def get_albums(self, artist_id, limit=99999, artist_name=""):
        return list(self.albums)

    def get_album_tracks(self, album_id, album_name="", artist_name=""):
        return list(self._tracks)


class EarlyStopListAtCollection(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod.save_library({"artists": []})
        self.dir = tempfile.mkdtemp()
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": self.dir,
                     "artists": [{"name": "Airfox", "zvuk_id": "z-art"}],
                     "blacklist": ["slowed"],
                     "duration_tolerance_sec": 15,
                     "fallback_to_closest": False,
                     "download_threads": 2,
                     "replace_wrong_versions": False,
                     "max_albums_per_artist": 100}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    return_value=dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        for target in (mon, "process_track",):
            pass
        p1 = mock.patch.object(mon, "process_track",
                               side_effect=lambda t, a, c, w=1: None)
        p1.start()
        self.addCleanup(p1.stop)
        p2 = mock.patch.object(mon.db_mod, "is_downloaded",
                               side_effect=lambda tid: False)
        p2.start()
        self.addCleanup(p2.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        db_mod.DB_PATH = self._db
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        shutil.rmtree(self.dir, ignore_errors=True)

    def _scan(self, tracks):
        mon.scan_artist(_FakeSource(tracks),
                        {"name": "Airfox", "zvuk_id": "z-art"}, self._cfg)

    def test_a_blacklisted_variant_never_enters_the_queue(self):
        tracks = [{"id": f"z-{i}", "name": n} for i, n in enumerate([
            "ARMAS BRANCAS", "ARMAS BRANCAS (SLOWED)",
            "ARMAS BRANCAS (SUPER SLOWED)", "ALTURA (SUPER SLOWED)"])]

        with mock.patch.object(mon, "process_track",
                               side_effect=lambda t, a, c, w=1: None) as p:
            self._scan(tracks)

        names = [c.args[0]["name"] for c in p.call_args_list]
        self.assertEqual(names, ["ARMAS BRANCAS"],
                         "slowed variants are stopped at collection")
        lib = lib_mod.load_library()
        slowed = [t for alb in lib["artists"][0]["albums"]
                  for t in alb["tracks"]
                  if "slowed" in t["name"].lower()]
        self.assertTrue(all(t.get("error_code") == "ERR-3"
                            for t in slowed),
                        "the filtered tracks are marked ERR-3 in the tree")

    def test_vocal_stripped_are_dropped_without_any_blacklist(self):
        self._cfg["blacklist"] = []
        tracks = [{"id": "z-1", "name": "Song"},
                  {"id": "z-2", "name": "Song (Karaoke Version)"}]

        with mock.patch.object(mon, "process_track",
                               side_effect=lambda t, a, c, w=1: None) as p:
            self._scan(tracks)

        names = [c.args[0]["name"] for c in p.call_args_list]
        self.assertEqual(names, ["Song"],
                         "караоке не попадает в очередь и без стоп-листа")

    def test_a_clean_track_is_not_touched(self):
        tracks = [{"id": "z-1", "name": "ARMAS BRANCAS"}]

        with mock.patch.object(mon, "process_track",
                               side_effect=lambda t, a, c, w=1: None) as p:
            self._scan(tracks)

        self.assertEqual(len(p.call_args_list), 1)


class ZvukBranchBehindTheFilter(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod.save_library({"artists": []})

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        shutil.rmtree(self.dir, ignore_errors=True)

    def _run(self, name, blacklist):
        cfg = {"save_folder": self.dir, "blacklist": blacklist,
               "artists": [], "download_threads": 1}
        with mock.patch.object(mon, "_zvuk_download") as zd, \
             mock.patch.object(mon.tags_mod, "tag_mp3"), \
             mock.patch.object(mon.covers_mod, "get_cover_url",
                               return_value=None), \
             mock.patch.object(mon.db_mod, "add_track"), \
             mock.patch.object(mon, "set_thread_state"):
            mon.process_track({"id": "zvuk-12345", "name": name,
                               "album_name": "alb", "duration_ms": 1},
                              "Airfox", cfg, 1)
        return zd

    def test_a_blacklisted_name_is_not_zvuk_downloaded(self):
        zd = self._run("ARMAS BRANCAS (SLOWED)", ["slowed"])
        zd.assert_not_called()

    def test_a_clean_name_still_downloads_via_zvuk(self):
        zd = self._run("ARMAS BRANCAS", ["slowed"])
        self.assertEqual(zd.call_count, 1)


if __name__ == "__main__":
    unittest.main()
