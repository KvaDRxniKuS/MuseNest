"""In-app auto-update on the scan timer.

The running app must pick up a new release from the branch the same way the
launcher does at boot: version check via APP_VERSION on the branch, zip from
codeload, user state (data/, downloads/) preserved, restart through start.py,
and the scheduled scan runs right after boot via the flag file.
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import updater as upd  # noqa: E402


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr("MuseNest-abc/" + name, data)
    return buf.getvalue()


class VersionCompare(unittest.TestCase):

    def test_parse_version(self):
        self.assertEqual(upd.parse_version('APP_VERSION = "0.5.42"'),
                         (0, 5, 42))
        self.assertEqual(upd.parse_version("0.5.42"), (0, 5, 42),
                         "a bare version string (current_version) parses too")
        self.assertIsNone(upd.parse_version("no version here"))
        self.assertIsNone(upd.parse_version('APP_VERSION = "x.y.z"'))

    def test_remote_version_uses_the_branch_config(self):
        calls = []

        def fake_get(url, timeout=0):
            calls.append(url)
            return b'APP_VERSION = "9.9.9"'
        with mock.patch.object(upd, "_http_get", side_effect=fake_get):
            self.assertEqual(upd.remote_version("main"), (9, 9, 9))
        self.assertTrue(calls[0].endswith("/main/core/config.py"))

    def test_channel_reader(self):
        d = tempfile.mkdtemp()
        ch = os.path.join(d, "update_channel.txt")
        with open(ch, "w", encoding="utf-8") as f:
            f.write("# comment\nbeta\n")
        with mock.patch.object(upd, "HERE", d):
            self.assertEqual(upd.read_channel(), "beta")
        shutil.rmtree(d, ignore_errors=True)


class CheckAndApply(unittest.TestCase):

    def setUp(self):
        self._here = upd.HERE
        upd.HERE = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(upd.HERE, ignore_errors=True)
        upd.HERE = self._here

    def _run(self, remote, **kw):
        with mock.patch.object(upd, "resolve_branch", return_value="main"), \
             mock.patch.object(upd, "remote_version", return_value=remote):
            return upd.check_and_apply({}, **kw)

    def test_up_to_date_does_nothing(self):
        from core import config as cfg_mod
        with mock.patch.object(upd, "current_version",
                               return_value="1.2.3"):
            res = self._run((1, 2, 3))
        self.assertEqual(res["action"], "up_to_date")
        self.assertFalse(os.path.exists(
            os.path.join(upd.HERE, "data", "scan_on_boot.flag")))

    def test_offline_is_a_no_op(self):
        res = self._run(None)
        self.assertEqual(res["action"], "offline")
        self.assertFalse(res["ok"])

    def test_new_version_downloads_marks_flag_and_reports(self):
        blob = _zip_bytes({"app.py": "NEW", "core/config.py": "NEW",
                           "data/config.json": '{"evil": true}',
                           "downloads/x.mp3": "music"})
        restart_calls = []
        with mock.patch.object(upd, "current_version",
                               return_value="0.5.42"), \
             mock.patch.object(upd, "_http_get", return_value=blob), \
             mock.patch.object(upd, "restart_now",
                               side_effect=lambda: restart_calls.append(1)):
            res = self._run((0, 5, 43), do_restart=True)

        self.assertEqual(res["action"], "updated")
        self.assertEqual(res["files"], 2)
        self.assertEqual(restart_calls, [1],
                         "restart goes through the patched hook")
        self.assertTrue(os.path.exists(
            os.path.join(upd.HERE, "data", "scan_on_boot.flag")),
            "the scan must run right after the restart")
        self.assertEqual(open(os.path.join(upd.HERE, "app.py")).read(),
                         "NEW")
        self.assertEqual(open(os.path.join(upd.HERE, "core",
                                           "config.py")).read(), "NEW")

    def test_user_state_survives_the_update(self):
        cfg = os.path.join(upd.HERE, "data", "config.json")
        os.makedirs(os.path.dirname(cfg))
        with open(cfg, "w", encoding="utf-8") as f:
            f.write('{"mine": true}')
        dl = os.path.join(upd.HERE, "downloads", "Song.mp3")
        os.makedirs(os.path.dirname(dl))
        with open(dl, "w", encoding="utf-8") as f:
            f.write("audio")
        ch = os.path.join(upd.HERE, "update_channel.txt")
        with open(ch, "w", encoding="utf-8") as f:
            f.write("beta\n")

        blob = _zip_bytes({"app.py": "NEW",
                           "data/config.json": '{"evil": true}',
                           "update_channel.txt": "stable\n",
                           "downloads/x.mp3": "x"})
        with mock.patch.object(upd, "current_version",
                               return_value="0.5.42"), \
             mock.patch.object(upd, "_http_get", return_value=blob), \
             mock.patch.object(upd, "restart_now", side_effect=lambda: None):
            self._run((0, 5, 43), do_restart=False)

        self.assertEqual(open(cfg).read(), '{"mine": true}',
                         "config.json is never overwritten")
        self.assertTrue(os.path.exists(dl),
                         "downloads/ is never touched")
        self.assertEqual(open(ch).read(), "beta\n",
                         "the channel choice is never overwritten")

    def test_flag_is_consumed_once(self):
        upd.mark_scan_on_boot()
        self.assertTrue(upd.take_scan_on_boot_flag())
        self.assertFalse(upd.take_scan_on_boot_flag())

    def test_force_reapplies_even_when_up_to_date(self):
        blob = _zip_bytes({"app.py": "NEW"})
        restart_calls = []
        with mock.patch.object(upd, "current_version",
                               return_value="1.2.3"), \
             mock.patch.object(upd, "_http_get", return_value=blob), \
             mock.patch.object(upd, "restart_now",
                               side_effect=lambda: restart_calls.append(1)):
            res = self._run((1, 2, 3), force=True)

        self.assertEqual(res["action"], "updated",
                         "force skips the version gate and re-applies")
        self.assertEqual(restart_calls, [1])
        self.assertEqual(open(os.path.join(upd.HERE,
                                           "app.py")).read(), "NEW")
        self.assertFalse(os.path.exists(
            os.path.join(upd.HERE, "data", "scan_on_boot.flag")),
            "a forced re-apply of the SAME build needs no restore scan")

    def test_a_new_version_still_marks_the_scan_flag(self):
        blob = _zip_bytes({"app.py": "NEW"})
        with mock.patch.object(upd, "current_version",
                               return_value="1.2.3"), \
             mock.patch.object(upd, "_http_get", return_value=blob), \
             mock.patch.object(upd, "restart_now", side_effect=lambda: None):
            res = self._run((1, 2, 4), force=True)

        self.assertEqual(res["action"], "updated")
        self.assertTrue(os.path.exists(
            os.path.join(upd.HERE, "data", "scan_on_boot.flag")))


if __name__ == "__main__":
    unittest.main()
