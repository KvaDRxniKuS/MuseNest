"""The UI category and the physical folder must never drift apart.

Changing an artist's genre in the UI used to rewrite only the config: files
stayed in the old genre folder while the card showed the new one. Now the
change physically relocates the artist's folder (any genre level), preserves
the album layout, updates tracks.db paths and removes emptied directories.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import library as lib_mod  # noqa: E402
from core import db as db_mod  # noqa: E402


def _touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"mp3data")
    return path


class MoveArtistFiles(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.cfg = {"save_folder": self.dir}

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_files_move_with_the_artist_across_genres(self):
        _touch(os.path.join(self.dir, "Рок", "Артист", "Альбом", "Песня.mp3"))
        db_mod.add_track("Артист", "Песня", "sp-1", "abc00000001",
                         os.path.join(self.dir, "Рок", "Артист", "Альбом",
                                      "Песня.mp3"), 180000)

        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Рок", new_genre="Поп")

        new_file = os.path.join(self.dir, "Поп", "Артист", "Альбом",
                                "Песня.mp3")
        self.assertTrue(os.path.exists(new_file),
                        "the album layout is preserved under the new genre")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок")),
                         "the emptied old genre folder is removed")
        self.assertEqual(res["moved"], 1)
        row = db_mod.get_row_by_spotify_id("sp-1")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(new_file),
                         "tracks.db points at the new location")

    def test_a_move_to_the_root_clears_the_genre_level(self):
        _touch(os.path.join(self.dir, "Рок", "Артист", "Песня.mp3"))

        lib_mod.move_artist_files(self.cfg, "Артист",
                                  old_genre="Рок", new_genre="")

        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "Артист", "Песня.mp3")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок")))

    def test_an_artist_is_found_even_when_the_old_genre_is_wrong(self):
        # The user moved the folder manually / the config lost history: the
        # walk must still find the artist at ANY genre level.
        _touch(os.path.join(self.dir, "Джаз", "Артист", "Песня.mp3"))

        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Рок", new_genre="Поп")

        self.assertEqual(res["moved"], 1)
        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "Поп", "Артист", "Песня.mp3")))

    def test_conflicts_keep_the_newer_file(self):
        new_file = _touch(os.path.join(self.dir, "Поп", "Артист",
                                       "Песня.mp3"))
        old = os.path.getmtime(new_file)
        old_file = _touch(os.path.join(self.dir, "Рок", "Артист",
                                       "Песня.mp3"))
        os.utime(old_file, (old - 1000, old - 1000))   # clearly older

        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Рок", new_genre="Поп")

        self.assertTrue(os.path.exists(new_file))
        self.assertFalse(os.path.exists(old_file))
        self.assertEqual(os.path.getmtime(new_file), old,
                         "the existing newer file is not clobbered")

    def test_idempotent_when_nothing_to_move(self):
        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Рок", new_genre="Поп")

        self.assertEqual(res["moved"], 0)

    def test_the_target_artist_folder_is_not_moved_onto_itself(self):
        # Artist already at the target: no move, files intact.
        f = _touch(os.path.join(self.dir, "Поп", "Артист", "Песня.mp3"))

        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Рок", new_genre="Поп")

        self.assertEqual(res["moved"], 0)
        self.assertTrue(os.path.exists(f))

    def test_db_rows_outside_the_artist_are_untouched(self):
        other = _touch(os.path.join(self.dir, "Другой", "Трек.mp3"))
        db_mod.add_track("Другой", "Трек", "sp-2", "abc00000002", other,
                         180000)

        lib_mod.move_artist_files(self.cfg, "Артист",
                                  old_genre="Рок", new_genre="Поп")

        row = db_mod.get_row_by_spotify_id("sp-2")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(other),
                         "another artist's rows stay untouched")

    def test_a_move_still_happens_when_old_genre_equals_new(self):
        # Regression: the config already holds the NEW genre (the client
        # sends it as old too) — the walk must still find the folder that
        # is actually lying in another genre.
        _touch(os.path.join(self.dir, "Рок", "Артист", "Песня.mp3"))

        res = lib_mod.move_artist_files(self.cfg, "Артист",
                                        old_genre="Поп", new_genre="Поп")

        self.assertEqual(res["moved"], 1)
        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "Поп", "Артист", "Песня.mp3")))

    def test_reconcile_relocates_artists_lagging_behind_the_config(self):
        # The reported bug: the category changed, the folder stayed in the
        # old genre, the scan re-downloaded into the new one -> duplicates.
        old_f = _touch(os.path.join(self.dir, "Рок", "Артист", "Альбом",
                                    "Песня.mp3"))
        new_f = _touch(os.path.join(self.dir, "Поп", "Артист", "Альбом",
                                    "Песня.mp3"))
        os.utime(old_f, (os.path.getmtime(new_f) - 1000,) * 2)
        with open(new_f, "wb") as f:
            f.write(b"fresh download")
        db_mod.add_track("Артист", "Песня", "sp-3", "abc00000003", new_f,
                         180000)
        cfg = {"save_folder": self.dir,
               "artists": [{"name": "Артист", "genre_path": "Поп"}]}

        res = lib_mod.reconcile_artists_files(cfg)

        self.assertTrue(os.path.exists(new_f))
        with open(new_f, "rb") as f:
            self.assertEqual(f.read(), b"fresh download",
                             "the newer re-downloaded file wins")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок")),
                         "the old duplicate folder is pruned")
        self.assertEqual(res["moved"], 0)   # duplicate was dropped, not moved
        row = db_mod.get_row_by_spotify_id("sp-3")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(new_f))

    def test_reconcile_moves_an_artist_the_config_points_elsewhere(self):
        _touch(os.path.join(self.dir, "Рок", "Артист", "Альбом",
                            "Песня.mp3"))
        db_mod.add_track("Артист", "Песня", "sp-4", "abc00000004",
                         os.path.join(self.dir, "Рок", "Артист", "Альбом",
                                      "Песня.mp3"), 180000)
        cfg = {"save_folder": self.dir,
               "artists": [{"name": "Артист", "genre_path": "Поп"}]}

        res = lib_mod.reconcile_artists_files(cfg)

        self.assertEqual(res["moved"], 1)
        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "Поп", "Артист", "Альбом", "Песня.mp3")))
        row = db_mod.get_row_by_spotify_id("sp-4")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(os.path.join(
                             self.dir, "Поп", "Артист", "Альбом",
                             "Песня.mp3")))

    def test_folder_move_relocates_the_whole_category(self):
        f1 = _touch(os.path.join(self.dir, "Рок", "Артист", "Альбом",
                                 "Песня.mp3"))
        f2 = _touch(os.path.join(self.dir, "Рок", "Второй", "Трек.mp3"))
        f3 = _touch(os.path.join(self.dir, "Рок", "Поджанр", "Третий",
                                 "Демо.mp3"))
        db_mod.add_track("Артист", "Песня", "sp-5", "abc00000005", f1,
                         180000)
        db_mod.add_track("Третий", "Демо", "sp-6", "abc00000006", f3,
                         180000)

        res = lib_mod.move_genre_folder(self.cfg, "Рок", "Метал/Рок")

        for o, n in ((f1, os.path.join(self.dir, "Метал", "Рок", "Артист",
                                       "Альбом", "Песня.mp3")),
                     (f2, os.path.join(self.dir, "Метал", "Рок", "Второй",
                                       "Трек.mp3")),
                     (f3, os.path.join(self.dir, "Метал", "Рок",
                                       "Поджанр", "Третий",
                                       "Демо.mp3"))):
            self.assertFalse(os.path.exists(o))
            self.assertTrue(os.path.exists(n),
                            f"{o} must be relocated preserving layout")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок")))
        self.assertEqual(res["moved"], 3)
        for sid, expect in (
                ("sp-5", os.path.join(self.dir, "Метал", "Рок", "Артист",
                                      "Альбом", "Песня.mp3")),
                ("sp-6", os.path.join(self.dir, "Метал", "Рок", "Поджанр",
                                      "Третий", "Демо.mp3"))):
            row = db_mod.get_row_by_spotify_id(sid)
            self.assertEqual(os.path.abspath(row["filepath"]),
                             os.path.abspath(expect))

    def test_folder_move_merges_into_an_existing_target(self):
        old_f = _touch(os.path.join(self.dir, "Рок", "Артист", "Песня.mp3"))
        new_f = _touch(os.path.join(self.dir, "Поп", "Артист", "Песня.mp3"))
        os.utime(old_f, (os.path.getmtime(new_f) - 1000,) * 2)
        with open(new_f, "wb") as f:
            f.write(b"fresh")

        res = lib_mod.move_genre_folder(self.cfg, "Рок", "Поп")

        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок")))
        self.assertTrue(os.path.exists(new_f))
        with open(new_f, "rb") as f:
            self.assertEqual(f.read(), b"fresh")

    def test_folder_move_is_a_noop_for_unknown_paths(self):
        res = lib_mod.move_genre_folder(self.cfg, "Нет", "Тоже/Нет")
        self.assertEqual(res["moved"], 0)

    def test_folder_move_renames_in_place(self):
        # «Рок» -> «Рок-музыка»: same parent, only the leaf changes — this
        # is what the ✏️ rename button does.
        f = _touch(os.path.join(self.dir, "Рок", "Артист", "Альбом",
                                "Песня.mp3"))
        db_mod.add_track("Артист", "Песня", "sp-7", "abc00000007", f,
                         180000)

        res = lib_mod.move_genre_folder(self.cfg, "Рок", "Рок-музыка")

        new_f = os.path.join(self.dir, "Рок-музыка", "Артист", "Альбом",
                             "Песня.mp3")
        self.assertFalse(os.path.exists(f))
        self.assertTrue(os.path.exists(new_f))
        self.assertEqual(res["moved"], 1)
        row = db_mod.get_row_by_spotify_id("sp-7")
        self.assertEqual(os.path.abspath(row["filepath"]),
                         os.path.abspath(new_f))

    def test_folder_move_renames_a_subfolder(self):
        # «Рок/Поджанр» -> «Рок/Метал»: the parent stays, the leaf moves.
        f = _touch(os.path.join(self.dir, "Рок", "Поджанр", "Артист",
                                "Песня.mp3"))

        lib_mod.move_genre_folder(self.cfg, "Рок/Поджанр", "Рок/Метал")

        self.assertTrue(os.path.exists(
            os.path.join(self.dir, "Рок", "Метал", "Артист", "Песня.mp3")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "Рок",
                                                     "Поджанр")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "Рок")),
                        "the parent folder stays in place")


if __name__ == "__main__":
    unittest.main()
