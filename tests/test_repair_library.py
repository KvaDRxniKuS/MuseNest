"""«Кнопка сканирования папки чинит всё, насколько возможно».

repair_library_files applies the dedup rules (0.5.40/0.5.41) to an EXISTING
library: same-named tracks are removed from the tree per artist, duplicate
files on disk are deleted (the copy in the album the tree prefers wins,
otherwise the newest), tracks.db rows are re-pointed at the kept files.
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
from core import db as db_mod  # noqa: E402
from core import verifier as ver_mod  # noqa: E402


def _touch(path, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"mp3")
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


class RepairLibrary(unittest.TestCase):

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": self.dir,
                     "artists": [{"name": "Артист", "genre_path": ""}]}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    return_value=dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        # seeded files are fake bytes: make the verifier see real audio
        dur = mock.patch.object(lib_mod, "_audio_duration_seconds",
                                return_value=210.0)
        dur.start()
        self.addCleanup(dur.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _seed_lib(self, lib):
        lib_mod.save_library(lib)

    def test_same_named_tracks_are_dropped_from_the_tree(self):
        self._seed_lib({"artists": [{
            "name": "Артист", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Wretched and Divine",
                 "album_type": "album",
                 "tracks": [{"id": "t-1", "name": "Song"},
                            {"id": "t-2", "name": "Unique"}]},
                {"id": "al-2", "name": "Ultimate Edition",
                 "album_type": "album",
                 "tracks": [{"id": "t-3", "name": "song"},
                            {"id": "t-4", "name": "Shadows"}]},
            ]}]})

        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["tracks_deduped"], 1,
                         "«song» normalizes to the same name as «Song»")
        lib = lib_mod.load_library()
        names = [t["name"] for alb in lib["artists"][0]["albums"]
                 for t in alb["tracks"]]
        self.assertEqual(sorted(n.lower() for n in names),
                         ["shadows", "song", "unique"])

    def test_duplicate_files_are_removed_and_db_repointed(self):
        keep = _touch(os.path.join(self.dir, "Артист", "Original",
                                   "Song.mp3"),
                      mtime=1000000000)
        dup = _touch(os.path.join(self.dir, "Артист", "Ultimate Edition",
                                  "Song.mp3"),
                     mtime=1000000500)   # newer — but the tree rules
        db_mod.add_track("Артист", "Song", "sp-1", "vid00000001", dup,
                         180000)
        self._seed_lib({"artists": [{
            "name": "Артист", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Original", "album_type": "album",
                 "tracks": [{"id": "t-1", "name": "Song"}]},
                {"id": "al-2", "name": "Ultimate Edition",
                 "album_type": "album", "tracks": []},
            ]}]})

        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["files_deduped"], 1)
        self.assertTrue(os.path.exists(keep))
        self.assertFalse(os.path.exists(dup),
                         "the copy in the album the tree prefers is kept")
        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(keep),
                         "the db points at the kept file — no re-download")

    def test_without_tree_preference_the_newest_file_wins(self):
        old = _touch(os.path.join(self.dir, "Артист", "A", "Song.mp3"),
                     mtime=1000000000)
        new = _touch(os.path.join(self.dir, "Артист", "B", "Song.mp3"),
                     mtime=1000000500)
        self._seed_lib({"artists": []})

        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["files_deduped"], 1)
        self.assertTrue(os.path.exists(new))
        self.assertFalse(os.path.exists(old))

    def test_non_duplicates_are_untouched(self):
        a = _touch(os.path.join(self.dir, "Артист", "Album", "Song.mp3"))
        b = _touch(os.path.join(self.dir, "Артист", "Album", "Other.mp3"))
        c = _touch(os.path.join(self.dir, "Другой", "Song.mp3"))
        self._seed_lib({"artists": []})

        lib_mod.repair_library_files(self._cfg)

        for p in (a, b, c):
            self.assertTrue(os.path.exists(p))

    def test_empty_album_folder_left_by_dedup_is_pruned(self):
        _touch(os.path.join(self.dir, "Артист", "Original", "Song.mp3"),
               mtime=1000000000)
        _touch(os.path.join(self.dir, "Артист", "Ultimate Edition",
                            "Song.mp3"), mtime=1000000500)
        self._seed_lib({"artists": [{
            "name": "Артист", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Original", "album_type": "album",
                 "tracks": [{"id": "t-1", "name": "Song"}]}]}]})

        lib_mod.repair_library_files(self._cfg)

        self.assertFalse(os.path.exists(os.path.join(
            self.dir, "Артист", "Ultimate Edition")),
            "an album folder emptied by the dedup is pruned")
        self.assertTrue(os.path.exists(os.path.join(
            self.dir, "Артист", "Original")))


class StopListCleanup(unittest.TestCase):

    def setUp(self):
        self._dur = mock.patch.object(lib_mod, "_audio_duration_seconds",
                                      return_value=210.0)
        self._dur.start()
        self.addCleanup(self._dur.stop)
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        lib_mod.save_library({"artists": []})
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": self.dir,
                     "artists": [{"name": "Airfox", "genre_path": ""}]}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    return_value=dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _seed(self, track_name, blacklist):
        self._cfg["blacklist"] = blacklist
        f = _touch(os.path.join(self.dir, "Airfox", "alb", "Song.mp3"),
                   mtime=1000000000)
        db_mod.add_track("Airfox", track_name, "sp-9", "vid00000009", f,
                         180000)
        return f

    def test_a_blacklisted_downloaded_track_is_deleted_with_its_row(self):
        f = self._seed("ARMAS BRANCAS (SLOWED)", ["slowed"])

        res = lib_mod.repair_library_files(self._cfg)

        self.assertFalse(os.path.exists(f),
                         "the file a stop list would refuse is gone")
        self.assertEqual(res["blacklist_deleted"], 1)
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-9"),
                          "the row is gone: a clean version may be "
                          "re-downloaded later")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Airfox",
                                                     "alb")),
                         "the emptied album folder is pruned")

    def test_a_karaoke_variant_is_deleted_without_any_blacklist(self):
        self._cfg["blacklist"] = []
        f = self._seed("Song (Karaoke Version)", [])

        res = lib_mod.repair_library_files(self._cfg)

        self.assertFalse(os.path.exists(f))
        self.assertEqual(res["blacklist_deleted"], 1)
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-9"))

    def test_a_clean_track_survives(self):
        f = self._seed("ARMAS BRANCAS", ["slowed"])

        res = lib_mod.repair_library_files(self._cfg)

        self.assertTrue(os.path.exists(f))
        self.assertEqual(res["blacklist_deleted"], 0)
        self.assertIsNotNone(db_mod.get_row_by_spotify_id("sp-9"))

    def test_a_song_named_like_the_stop_word_survives(self):
        # «Минус» is the song's OWN name (no qualifier brackets): a name
        # match on the base song is not a variant.
        f = self._seed("Минус", [])

        res = lib_mod.repair_library_files(self._cfg)

        self.assertTrue(os.path.exists(f))
        self.assertEqual(res["blacklist_deleted"], 0)

    def test_a_missing_file_still_cleans_the_row(self):
        self._cfg["blacklist"] = ["slowed"]
        db_mod.add_track("Airfox", "Song (SLOWED)", "sp-10", "vid0000001",
                         os.path.join(self.dir, "gone.mp3"), 180000)

        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["blacklist_deleted"], 1)
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-10"))


class MetadataAudit(unittest.TestCase):
    """Верификация контента (0.5.63, раньше аудит 0.5.59): подкасты/
    интервью/концерты, скачанные ВМЕСТО трека, обклеены правильными
    ID3-тегами — честные сигналы: длительность аудио против duration_ms
    и читаемость файла. С 0.5.63 нечитаемый мусор УДАЛЯЕТСЯ (раньше
    переживал как «нет вердикта») — это битый файл, не песня."""

    def setUp(self):
        self._dur = mock.patch.object(lib_mod, "_audio_duration_seconds",
                                      return_value=210.0)
        self._dur.start()
        self.addCleanup(self._dur.stop)
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": self.dir,
                     "artists": [{"name": "Altare", "genre_path": ""}]}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    return_value=dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _seed_lib(self, lib):
        lib_mod.save_library(lib)

    def _seed_tree(self, artist="Altare", track="Shine"):
        self._seed_lib({"artists": [{
            "name": artist, "id": "a-1", "albums": [
                {"id": "al-1", "name": "Album", "album_type": "album",
                 "tracks": [{"id": "t-1", "name": track,
                             "downloaded": True}]}]}]})

    def _seed_row(self, track="Shine", artist="Altare", duration_ms=210000):
        f = _touch(os.path.join(self.dir, artist, "Album",
                                "%s.mp3" % track.replace(" ", "_")))
        db_mod.add_track(artist, track, "sp-audit-1", "vid0000001",
                         f, duration_ms)
        return f

    def test_a_podcast_file_is_deleted_with_its_row(self):
        self._seed_tree()
        f = self._seed_row()          # метаданные обещают 210 с
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=3600.0):   # а скачан подкаст
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 1)
        self.assertFalse(os.path.exists(f))
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-audit-1"))
        lib = lib_mod.load_library()
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertFalse(trk["downloaded"],
                         "дерево сброшено — скан перекачает заново")

    def test_a_normal_song_survives(self):
        self._seed_tree()
        f = self._seed_row()
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=208.0):
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 0)
        self.assertTrue(os.path.exists(f))
        self.assertIsNotNone(db_mod.get_row_by_spotify_id("sp-audit-1"))

    def test_small_deviation_is_tolerated(self):
        self._seed_tree()
        f = self._seed_row()                      # 210 с ожидается
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=230.0):   # 20 с — не подкаст
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 0)
        self.assertTrue(os.path.exists(f))

    def test_metadata_without_duration_is_never_deleted(self):
        self._seed_tree()
        f = self._seed_row(duration_ms=0)         # длительность неизвестна
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=3600.0):
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 0)
        self.assertTrue(os.path.exists(f))

    def test_unreadable_garbage_is_deleted(self):
        # мусорные байты — mutagen вернёт None: это битый файл, верификатор
        # удаляет его (строка и дерево сбрасываются — перекачается)
        self._dur.stop()          # пусть verify увидит реальные байты
        self._seed_tree()
        f = self._seed_row()
        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 1)
        self.assertEqual(res["verified_bad"], 1)
        self.assertFalse(os.path.exists(f))
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-audit-1"))

    def test_a_track_metadata_longer_than_20min_is_deleted(self):
        # сам «трек» в метаданных — часовой эпизод подкаста (ветка Zvuk
        # отдал эпизод как трек): файл-vs-метаданные бессмысленны, удаляем
        self._seed_tree(track="Подкаст про музыку")
        f = self._seed_row(track="Подкаст про музыку", duration_ms=3600000)
        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 1)
        self.assertFalse(os.path.exists(f))
        self.assertIsNone(db_mod.get_row_by_spotify_id("sp-audit-1"))


class VerificationStage(unittest.TestCase):
    """Этап 4 ремонта — верификатор (0.5.63): прохождение ставит метку
    (дерево + COMM в файле), метка ТЕКУЩЕЙ версии делает файл «дёшево
    пропускаемым», бамп версии заставляет перепроверить."""

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self._load_cfg = cfg_mod.load_config
        self._cfg = {"save_folder": self.dir,
                     "artists": [{"name": "Артист", "genre_path": ""}]}
        patcher = mock.patch.object(cfg_mod, "load_config",
                                    return_value=dict(self._cfg))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _seed(self, track="Song"):
        """Реально открываемый mutagen файл (ID3v2-заголовок) + строка БД
        + дерево; длительность мокается в самих тестах."""
        path = os.path.join(self.dir, "Артист", "Album", "%s.mp3" % track)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"ID3\x03\x00\x00" + b"\x00" * 8)
        db_mod.add_track("Артист", track, "sp-ver-1", "vid0000001",
                         path, 210000)
        lib_mod.save_library({"artists": [{
            "name": "Артист", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Album", "album_type": "album",
                 "tracks": [{"id": "t-1", "name": track,
                             "downloaded": True}]}]}]})
        return path

    def test_passing_file_gets_the_tree_mark_and_counts(self):
        f = self._seed()
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=211.0):
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["verified_ok"], 1)
        self.assertEqual(res["verified_bad"], 0)
        self.assertTrue(os.path.exists(f))
        lib = lib_mod.load_library()
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertEqual((trk.get("verified") or {}).get("v"),
                         ver_mod.VERIFIER_VERSION)

    def test_current_stamp_skips_the_file_cheaply(self):
        f = self._seed()
        self.assertTrue(ver_mod.write_stamp(f))
        # no duration mock: a real mutagen read would fail on the fake
        # payload — the cheap skip must not even try
        res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["verified_ok"], 1)
        self.assertEqual(res["verified_bad"], 0)
        lib = lib_mod.load_library()
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertEqual((trk.get("verified") or {}).get("v"),
                         ver_mod.VERIFIER_VERSION)

    def test_replacement_log_carries_the_reason(self):
        # «давай писать логи замены верификатором с указанием причины»:
        # в логе — код причины И человекочитаемое объяснение (длительности
        # с обеих сторон, допуск), и судьба файла.
        f = self._seed(track="Song")
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=3600.0), \
                mock.patch.object(lib_mod.status, "log") as fake_log:
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["verified_bad"], 1)
        messages = [c.args[0] % c.args[1:] if c.args else ""
                    for c in fake_log.info.call_args_list]
        repl = [m for m in messages if "Замена верификатором" in m]
        self.assertTrue(repl, "замена должна быть в логе: %s" % messages)
        line = repl[0]
        self.assertIn("duration", line, "код причины: %s" % line)
        self.assertIn("Артист — Song", line, "кто заменяется: %s" % line)
        self.assertIn("аудио 3600 с против метаданных 210 с", line,
                      "человеческая причина: %s" % line)
        self.assertIn("допуск 30 с", line, "порог в логе: %s" % line)
        self.assertIn("перекачается", line, "судьба файла: %s" % line)

        # счётчики по причинам + итоговая сводка
        self.assertEqual(res["verified_by_code"], {"duration": 1})
        summary = [m for m in messages if "Верификация: проверено" in m]
        self.assertTrue(summary)
        self.assertIn("duration: 1", summary[0])

    def test_fully_stamped_library_reports_no_recheck(self):
        # все файлы уже помечены текущей версией: понятная сводка «не нужна»
        f = self._seed()
        self.assertTrue(ver_mod.write_stamp(f))
        with mock.patch.object(lib_mod.status, "log") as fake_log:
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["already_stamped"], 1)
        messages = [c.args[0] % c.args[1:] if c.args else ""
                    for c in fake_log.info.call_args_list]
        self.assertTrue(any("перепроверка не требуется" in m
                            for m in messages), messages)

    def test_repair_stats_carry_all_report_fields(self):
        # «где отчет по замене файлов после верификатора?» — stats должен
        # содержать всё, что показывается в отчёте job'а и сводке лога
        f = self._seed(track="Song")
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=3600.0):
            res = lib_mod.repair_library_files(self._cfg)

        for field in ("metadata_deleted", "verified_by_code",
                      "already_stamped", "verified_ok", "verified_bad",
                      "tracks_deduped", "files_deduped", "db_updated",
                      "blacklist_deleted"):
            self.assertIn(field, res, field)
        self.assertEqual(res["metadata_deleted"], 1)
        self.assertEqual(res["verified_by_code"], {"duration": 1})

    def test_clean_run_reports_zero_replacements(self):
        f = self._seed(track="Song")
        with mock.patch.object(lib_mod, "_audio_duration_seconds",
                               return_value=211.0):
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["metadata_deleted"], 0)
        self.assertEqual(res["verified_by_code"], {})
        self.assertEqual(res["verified_ok"], 1)

    def test_version_bump_reverifies_a_stale_stamp(self):
        f = self._seed()
        self.assertTrue(ver_mod.write_stamp(f, version=1))
        with mock.patch.object(ver_mod, "VERIFIER_VERSION", 2), \
                mock.patch.object(lib_mod, "_audio_duration_seconds",
                                  return_value=211.0):
            res = lib_mod.repair_library_files(self._cfg)

        self.assertEqual(res["verified_ok"], 1)
        self.assertEqual(ver_mod.read_stamp(f), 2)
        lib = lib_mod.load_library()
        trk = lib["artists"][0]["albums"][0]["tracks"][0]
        self.assertEqual((trk.get("verified") or {}).get("v"), 2)


if __name__ == "__main__":
    unittest.main()
