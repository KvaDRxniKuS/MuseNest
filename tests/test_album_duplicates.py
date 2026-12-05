"""Zvuk-альбомы с копиями: одна и та же песня 5 раз в одном альбоме.

Some Zvuk albums list the SAME track several times — identical name, no
qualifier marks, different ids each. Without a filter every copy downloads
into the same output path (4 threads busy with one song, as the user saw).
The scan now deduplicates by normalized track name inside each album.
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
from core import status  # noqa: E402


class _FakeSource:
    """Zvuk-shaped source: one album, the same song listed 5 times."""

    priority = "zvuk"

    def __init__(self):
        self.album = {"id": "alb-1", "name": "brutal", "album_type": "album"}
        self.tracks = [{"id": f"z-{i}", "name": "brutal.exe"}
                       for i in range(5)]
        self.tracks.append({"id": "z-ok", "name": "NO MOMENTO"})

    def get_artist(self, artist_id):
        return {"id": artist_id, "name": "Airfox"}

    def get_albums(self, artist_id, limit=99999, artist_name=""):
        return [self.album]

    def get_album_tracks(self, album_id, album_name="", artist_name=""):
        return list(self.tracks)


class AlbumNameDuplicates(unittest.TestCase):

    def setUp(self):
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self.dir = tempfile.mkdtemp()
        self.cfg = {"save_folder": self.dir, "artists": [], "blacklist": [],
                    "duration_tolerance_sec": 15, "fallback_to_closest":
                    False, "download_threads": 2, "replace_wrong_versions":
                    False, "max_albums_per_artist": 100}
        self.src = _FakeSource()
        self.submitted = []
        # No real downloads: process_track is replaced by a recorder, the
        # library sync is a stub, nothing is "already downloaded".
        patches = [
            mock.patch.object(mon, "process_track",
                              side_effect=lambda t, a, c, w=1:
                              self.submitted.append(t["name"])),
            mock.patch.object(mon.db_mod, "is_downloaded",
                              side_effect=lambda tid: False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        db_mod.DB_PATH = self._db
        shutil.rmtree(self.dir, ignore_errors=True)

    def _scan(self):
        mon.mon_reset_counters() if hasattr(mon, "mon_reset_counters") else None
        self.submitted.clear()
        mon.scan_artist(self.src, {"name": "Airfox", "zvuk_id": "z-art"},
                        self.cfg)
        return self.submitted

    def test_one_copy_of_a_duplicated_track_is_downloaded(self):
        submitted = self._scan()

        self.assertEqual(submitted.count("brutal.exe"), 1,
                         "5 copies in the album -> a single download")
        self.assertEqual(submitted.count("NO MOMENTO"), 1)
        self.assertEqual(len(submitted), 2)

    def test_a_unique_track_name_is_never_dropped(self):
        self.src.tracks = [{"id": "z-1", "name": "brutal.exe"},
                           {"id": "z-2", "name": "NO MOMENTO"},
                           {"id": "z-3", "name": "Brutal.EXE"}]

        submitted = self._scan()

        # «Brutal.EXE» is the same song by normalized name: only 2 survive.
        self.assertEqual(len(submitted), 2)
        self.assertIn("brutal.exe", submitted)
        self.assertIn("NO MOMENTO", submitted)

    def test_the_same_name_in_another_album_is_deduped(self):
        # «Wretched and Divine» vs «Wretched and Divine: Ultimate Edition»:
        # the same song in two releases is ONE track for the artist.
        src_album = self.src.album

        def _albums(*a, **k):
            return [src_album,
                    {"id": "alb-2", "name": "single", "album_type": "single"}]
        self.src.get_albums = _albums

        def _tracks(album_id, album_name="", artist_name=""):
            # Different albums -> different track ids (as on the platform).
            return [{"id": f"{album_id}-t", "name": "brutal.exe"}]
        self.src.get_album_tracks = _tracks

        submitted = self._scan()

        self.assertEqual(submitted.count("brutal.exe"), 1,
                         "one artist must not have two same-named tracks")

    def test_the_full_album_copy_wins_over_the_single(self):
        # The single comes first in the source order, but the full album
        # must win the right to carry the song.
        def _albums(*a, **k):
            return [{"id": "alb-2", "name": "single", "album_type": "single"},
                    self.src.album]
        self.src.get_albums = _albums

        def _tracks(album_id, album_name="", artist_name=""):
            return [{"id": f"{album_id}-t", "name": "brutal.exe"}]
        self.src.get_album_tracks = _tracks

        folders = []

        def _recorder(t, a, c, w=1):
            self.submitted.append(t["name"])
            folders.append(t["album_name"])
        self.src_patcher = mock.patch.object(mon, "process_track",
                                             side_effect=_recorder)
        self.src_patcher.start()
        self.addCleanup(self.src_patcher.stop)

        submitted = self._scan()

        self.assertEqual(submitted.count("brutal.exe"), 1)
        self.assertEqual(folders, ["brutal"],
                         "the full album's copy is the one downloaded")


if __name__ == "__main__":
    unittest.main()
