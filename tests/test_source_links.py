"""Track source-page links (0.5.66): every tree track the UI can link to
its DOWNLOADER page — YouTube watch (tracks.db youtube_id) or Zvuk track
page (zvuk- ids are self-describing) — «иначе приходится открывать мп3
блокнотом и вырывать ссылку»."""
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


class SourceLinks(unittest.TestCase):

    def setUp(self):
        self._lib_path = lib_mod._LIBRARY_PATH
        lib_mod._LIBRARY_PATH = os.path.join(tempfile.mkdtemp(),
                                             "library.json")
        self._db = db_mod.DB_PATH
        db_mod.DB_PATH = os.path.join(tempfile.mkdtemp(), "tracks.db")
        db_mod.init()
        self._load_cfg = cfg_mod.load_config
        patcher = mock.patch.object(
            cfg_mod, "load_config",
            return_value={"save_folder": tempfile.mkdtemp(),
                          "artists": [{"name": "Altare", "genre_path": ""},
                                      {"name": "FFH", "genre_path": ""}]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cfg_mod.load_config = self._load_cfg
        shutil.rmtree(os.path.dirname(lib_mod._LIBRARY_PATH),
                      ignore_errors=True)
        lib_mod._LIBRARY_PATH = self._lib_path
        db_mod.DB_PATH = self._db

    def _seed(self, tracks):
        lib_mod.save_library({"artists": [{
            "name": "Altare", "id": "a-1", "albums": [
                {"id": "al-1", "name": "Album", "album_type": "album",
                 "tracks": tracks}]}]})

    def test_zvuk_id_builds_the_track_page(self):
        self._seed([{"id": "zvuk-123456", "name": "Song"}])

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        self.assertEqual(trk["source_url"], "https://zvuk.com/track/123456")
        self.assertEqual(trk["source"], "zvuk")

    def test_youtube_link_from_the_db_row(self):
        self._seed([{"id": "sp-1", "name": "Shine"}])
        db_mod.add_track("Altare", "Shine", "sp-1", "vid00000111",
                         os.path.join(tempfile.mkdtemp(), "s.mp3"), 210000)

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        self.assertEqual(trk["source_url"],
                         "https://www.youtube.com/watch?v=vid00000111")
        self.assertEqual(trk["source"], "youtube")

    def test_case_insensitive_match(self):
        self._seed([{"id": "sp-1", "name": "SHINE"}])
        db_mod.add_track("altare", "shine", "sp-1", "vid00000222",
                         os.path.join(tempfile.mkdtemp(), "s.mp3"), 210000)

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        self.assertEqual(trk["source_url"],
                         "https://www.youtube.com/watch?v=vid00000222")

    def test_no_row_no_link(self):
        self._seed([{"id": "sp-x", "name": "Unheard"}])

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        self.assertNotIn("source_url", trk)
        self.assertNotIn("source", trk)

    def test_newest_row_wins_for_replaced_downloads(self):
        self._seed([{"id": "sp-1", "name": "Shine"}])
        db_mod.add_track("Altare", "Shine", "sp-old", "vid00000333",
                         os.path.join(tempfile.mkdtemp(), "a.mp3"), 210000)
        db_mod.add_track("Altare", "Shine", "sp-1", "vid00000444",
                         os.path.join(tempfile.mkdtemp(), "b.mp3"), 210000)

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        # add_track updates the sp-1 row last -> its youtube_id is freshest
        self.assertEqual(trk["source_url"],
                         "https://www.youtube.com/watch?v=vid00000444")

    def test_library_endpoint_exposes_the_links(self):
        self._seed([{"id": "zvuk-999", "name": "Song"}])
        import app as app_mod
        payload = app_mod.app.test_client().get("/api/library").get_json()
        trk = payload["artists"][0]["albums"][0]["tracks"][0]
        self.assertEqual(trk["source_url"], "https://zvuk.com/track/999")

    def test_broken_zvuk_id_is_left_alone(self):
        self._seed([{"id": "zvuk-", "name": "Weird"}])

        lib = lib_mod.attach_source_urls(lib_mod.load_library())
        trk = lib["artists"][0]["albums"][0]["tracks"][0]

        self.assertNotIn("source_url", trk)


if __name__ == "__main__":
    unittest.main()
