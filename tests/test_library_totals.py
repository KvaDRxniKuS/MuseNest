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


class _CfgPatchHelper:
    """Перенаправляет cfg_mod.CONFIG_PATH во временный файл (ключ кеша
    агрегата смотрит на его mtime) с возвратом настоящего пути в конце."""

    def __init__(self, cfg_mod, box):
        self._cfg_mod = cfg_mod
        self._box = box
        self._orig = cfg_mod.CONFIG_PATH

    def set_tmp_config(self, path):
        self._cfg_mod.CONFIG_PATH = path

    def stop(self):
        self._cfg_mod.CONFIG_PATH = self._orig


class LibraryTotals(unittest.TestCase):

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod._TOTALS_CACHE["key"] = None
        lib_mod._TOTALS_CACHE["data"] = None
        # нормализация дерева сверяет артистов с конфигом — даём «Артиста»
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": tempfile.mkdtemp(),
                     "artists": [{"name": "Артист", "genre_path": ""}]}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    side_effect=lambda: dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self._cfg_patcher = _CfgPatchHelper(cfg_mod, self._cfg)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        self._cfg_patcher.stop()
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

    def test_by_artist_percent_excludes_stoplisted(self):
        # «процент скачанных ЗА ВЫЧЕТОМ стоп-листных»: eligible = total -
        # stoplist; 100 %, когда все подходящие на диске; eligible=0 -> 100
        self._seed([
            _trk("Ok", downloaded=True),
            _trk("Stop", error_code="ERR-3", no_match=True),
            _trk("Err", error_code="ERR-2", no_match=True),
            _trk("Fresh"),
        ])

        t = lib_mod.library_totals()

        a = t["by_artist"]["Артист"]
        self.assertEqual(a["total"], 4)
        self.assertEqual(a["downloaded"], 1)
        self.assertEqual(a["stoplist"], 1)
        self.assertEqual(a["eligible"], 3)
        self.assertEqual(a["percent"], 33)

    def test_perfect_artist_is_100(self):
        self._seed([_trk("A", downloaded=True), _trk("B", downloaded=True)])

        a = lib_mod.library_totals()["by_artist"]["Артист"]

        self.assertEqual(a["percent"], 100)
        self.assertEqual(a["eligible"], 2)

    def test_all_stoplisted_is_vacuously_100(self):
        self._seed([_trk("Only", error_code="ERR-3", no_match=True)])

        a = lib_mod.library_totals()["by_artist"]["Артист"]

        self.assertEqual(a["eligible"], 0)
        self.assertEqual(a["percent"], 100)

    def test_live_blacklist_reclassifies_pending_without_rescan(self):
        # «при обновлении стоп листов - пересчитывается»: pending трек,
        # подходящий НОВОМУ стоп-листу, уходит из знаменателя сразу
        self._seed([_trk("Song", downloaded=True),
                    _trk("Song (Slowed)")])
        first = lib_mod.library_totals()
        self.assertEqual(first["by_artist"]["Артист"]["percent"], 50)

        # стоп-лист обновился (config mtime + новый конфиг)
        cfg_path = os.path.join(tempfile.mkdtemp(), "config.json")
        self._cfg_patcher.set_tmp_config(cfg_path)
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write("{}")
        self._cfg["blacklist"] = ["slowed"]
        second = lib_mod.library_totals_cached()

        a = second["by_artist"]["Артист"]
        self.assertEqual(a["stoplist"], 1)          # Song 2 теперь стоп
        self.assertEqual(a["eligible"], 1)
        self.assertEqual(a["percent"], 100)         # остальное скачано

    def test_config_change_invalidates_the_cache(self):
        cfg_path = os.path.join(tempfile.mkdtemp(), "config.json")
        self._cfg_patcher.set_tmp_config(cfg_path)
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write("{}")
        self._seed([_trk("X", downloaded=True)])
        lib_mod.library_totals_cached()
        first_obj = lib_mod._TOTALS_CACHE["data"]

        import time
        with open(cfg_path, "a", encoding="utf-8") as f:
            f.write(" ")
        time.sleep(0.01)
        self._seed([_trk("X", downloaded=True), _trk("Y")])
        second_obj = lib_mod.library_totals_cached()

        self.assertIsNot(first_obj, second_obj,
                         "изменение библиотеки пересчитывает сразу")
        self.assertEqual(second_obj["total"], 2)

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
