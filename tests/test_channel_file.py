"""Update channel resolution (0.5.57): ONE rule for both readers.

start.py (run.bat boot) and core/updater.py (in-app checks) must resolve
the channel identically. The old pair of readers disagreed: start.py read
ONLY the root update_channel.txt and auto-created a default «stable»
there — silently overriding a deliberate data/update_channel.txt «beta».
run.bat then pulled main (0.5.50) on every boot (a downgrade loop that
looked like «the force button / restart does nothing»), while the user
believed they were on beta."""
import contextlib
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import updater as upd  # noqa: E402
import start as launcher  # noqa: E402

ROOT_BETA = "# MuseNest update channel\nbeta\n"
ROOT_STABLE_DEFAULT = ("# MuseNest update channel\n"
                       "# stable  - only main\n"
                       "# beta    - newest GitHub branch\n"
                       "stable\n")


@contextlib.contextmanager
def mock_heredir(mod, path):
    """Point a module's HERE/_channel paths at a tmp dir."""
    with mock.patch.object(mod, "HERE", path):
        if hasattr(mod, "CHANNEL_FILE"):
            with mock.patch.object(
                    mod, "CHANNEL_FILE",
                    os.path.join(path, "update_channel.txt")):
                yield
        else:
            yield


class ChannelParsing(unittest.TestCase):

    def test_variants(self):
        self.assertEqual(upd.parse_channel("beta\n"), "beta")
        self.assertEqual(upd.parse_channel("# x\nDEV\n"), "beta")
        self.assertEqual(upd.parse_channel("nightly"), "beta")
        self.assertEqual(upd.parse_channel("stable\n"), "stable")
        self.assertEqual(upd.parse_channel("main"), "stable")
        self.assertEqual(upd.parse_channel("master"), "stable")
        self.assertEqual(upd.parse_channel(""), "stable")

    def test_bom_and_comments_are_tolerated(self):
        self.assertEqual(upd.parse_channel("\ufeff# ch\nbeta\n"), "beta")


class ChannelFilePriority(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data_dir = os.path.join(self.tmp, "data")
        os.makedirs(self.data_dir, exist_ok=True)

    def _root(self, text):
        with open(os.path.join(self.tmp, "update_channel.txt"), "w",
                  encoding="utf-8") as f:
            f.write(text)

    def _data(self, text):
        with open(os.path.join(self.data_dir, "update_channel.txt"), "w",
                  encoding="utf-8") as f:
            f.write(text)

    def test_data_beta_beats_root_stable_default(self):
        # THE regression: an auto-created root «stable» must not mute a
        # deliberate data/ «beta» — in either reader.
        self._data("beta\n")
        self._root(ROOT_STABLE_DEFAULT)
        with mock_heredir(upd, self.tmp):
            self.assertEqual(upd.read_channel(), "beta")
        with mock_heredir(launcher, self.tmp):
            self.assertEqual(launcher.read_channel(), "beta")

    def test_root_beta_when_no_data_file(self):
        self._root(ROOT_BETA)
        with mock_heredir(upd, self.tmp):
            self.assertEqual(upd.read_channel(), "beta")
        with mock_heredir(launcher, self.tmp):
            self.assertEqual(launcher.read_channel(), "beta")

    def test_no_files_at_all_is_stable(self):
        with mock_heredir(upd, self.tmp):
            self.assertEqual(upd.read_channel(), "stable")

    def test_launcher_autocreate_writes_root_only(self):
        with mock_heredir(launcher, self.tmp):
            self.assertEqual(launcher.read_channel(), "stable")
        self.assertTrue(os.path.isfile(
            os.path.join(self.tmp, "update_channel.txt")))
        self.assertFalse(os.path.exists(
            os.path.join(self.data_dir, "update_channel.txt")))

    def test_status_endpoint_exposes_channel_and_version(self):
        import app as app_mod
        from core import config as cfg
        client = app_mod.app.test_client()
        payload = client.get("/api/status").get_json()
        self.assertEqual(payload.get("app_version"), cfg.APP_VERSION)
        self.assertIn(payload.get("update_channel"), ("stable", "beta"))


if __name__ == "__main__":
    unittest.main()
