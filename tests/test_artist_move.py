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


if __name__ == "__main__":
    unittest.main()
