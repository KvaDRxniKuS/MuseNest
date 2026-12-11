"""Метрика «Всего» (0.5.62): агрегат по ВСЕМ трекам ВСЕХ артистов.

Скановые счётчики («Скачано», «Пропущено») обнуляются при каждом скане;
эта метрика живёт в дереве и отвечает на вопрос «сколько из всех треков
пропущено по стоп-листам, сколько по ошибкам (каким) и сколько скачано».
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


def _trk(name, **flags):
    t = {"id": "t-" + name, "name": name}
    t.update(flags)
    return t


class LibraryTotals(unittest.TestCase):

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod._TOTALS_CACHE["key"] = None
        lib_mod._TOTALS_CACHE["data"] = None
        # нормализация дерева сверяет артистов с конфигом — даём «Артиста»
        self._load_cfg = cfg_mod.load_config
        patcher = mock.patch.object(
            cfg_mod, "load_config",
            return_value={"save_folder": tempfile.mkdtemp(),
                          "artists": [{"name": "Артист",
                                       "genre_path": ""}]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path

    def _seed(self, tracks):
        lib_mod.save_library({"artists": [{
            "name": "Артист", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Album", "album_type": "album",
                 "tracks": tracks}]}]})

    def test_breakdown_by_verdict(self):
        self._seed([
            _trk("Ok", downloaded=True),
            _trk("Stop", error_code="ERR-3", no_match=True),
            _trk("Err2", error_code="ERR-2", no_match=True),
            _trk("Err4a", error_code="ERR-4"),
            _trk("Err4b", error_code="ERR-4"),
            _trk("Fresh"),
        ])

        t = lib_mod.library_totals()

        self.assertEqual(t["total"], 6)
        self.assertEqual(t["downloaded"], 1)
        self.assertEqual(t["stoplist"], 1)
        self.assertEqual(t["errors"], 3)
        self.assertEqual(t["err_by_code"], {"ERR-2": 1, "ERR-4": 2})
        self.assertEqual(t["pending"], 1)

    def test_downloaded_ignores_a_stale_code(self):
        self._seed([_trk("Replaced", downloaded=True, error_code="")])

        t = lib_mod.library_totals()

        self.assertEqual(t["downloaded"], 1)
        self.assertEqual(t["errors"], 0)

    def test_empty_library_is_all_zeros(self):
        self._seed([])

        t = lib_mod.library_totals()

        self.assertEqual(t["total"], 0)
        self.assertEqual(t["downloaded"], 0)
        self.assertEqual(t["stoplist"], 0)
        self.assertEqual(t["errors"], 0)
        self.assertEqual(t["pending"], 0)

    def test_cached_until_the_file_changes(self):
        self._seed([_trk("Ok", downloaded=True)])
        first = lib_mod.library_totals_cached()
        self.assertEqual(lib_mod.library_totals_cached()["total"], 1)
        self.assertIs(lib_mod.library_totals_cached(), first,
                      "same file state serves the cached dict")

        # новый файл (mtime/size меняются) — пересчёт немедленный
        self._seed([_trk("Ok", downloaded=True),
                    _trk("Stop", error_code="ERR-3")])
        second = lib_mod.library_totals_cached()
        self.assertEqual(second["total"], 2)
        self.assertEqual(second["stoplist"], 1)

    def test_status_endpoint_exposes_totals(self):
        self._seed([_trk("Ok", downloaded=True),
                    _trk("Stop", error_code="ERR-3", no_match=True),
                    _trk("Err", error_code="ERR-2", no_match=True),
                    _trk("Fresh")])
        import app as app_mod
        payload = app_mod.app.test_client().get("/api/status").get_json()
        t = payload.get("totals") or {}
        self.assertEqual(t.get("total"), 4)
        self.assertEqual(t.get("downloaded"), 1)
        self.assertEqual(t.get("stoplist"), 1)
        self.assertEqual(t.get("err_by_code"), {"ERR-2": 1})


if __name__ == "__main__":
    unittest.main()
