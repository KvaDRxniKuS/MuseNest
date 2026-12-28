"""Резолвер ffmpeg (0.5.83).

«ffmpeg не найден — конвертация в mp3 не сработает»: shutil.which пропускал
три рабочих варианта установки. resolve_ffmpeg() ищет по порядку: cfg
«ffmpeg_path» → PATH → портативный ffmpeg(.exe) рядом с app.py / в bin/ →
встроенный бинарник imageio-ffmpeg; None = честный «как починить».
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import ffmpeg_bin as fb  # noqa: E402
from core import zvuk as zv_mod    # noqa: E402
from core import youtube as yt_mod # noqa: E402


class ResolveOrder(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.d, ignore_errors=True))

    def test_explicit_config_file_wins(self):
        fake = os.path.join(self.d, "ffmpeg")
        open(fake, "w").close()
        with mock.patch.object(fb.shutil, "which",
                               return_value="/from/path/ffmpeg"):
            self.assertEqual(fb.resolve_ffmpeg({"ffmpeg_path": fake}), fake)

    def test_explicit_config_directory(self):
        os.mkdir(os.path.join(self.d, "sub"))
        fake = os.path.join(self.d, "sub", "ffmpeg.exe")
        open(fake, "w").close()
        self.assertEqual(fb.resolve_ffmpeg(
            {"ffmpeg_path": os.path.join(self.d, "sub")}), fake)

    def test_path_lookup_second(self):
        with mock.patch.object(fb.shutil, "which",
                               return_value="/usr/bin/ffmpeg"), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertEqual(fb.resolve_ffmpeg({}), "/usr/bin/ffmpeg")

    def test_portable_next_to_the_app(self):
        base = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(base, ignore_errors=True))
        portable = os.path.join(base, "bin", "ffmpeg.exe")
        os.makedirs(os.path.dirname(portable))
        open(portable, "w").close()
        with mock.patch.object(fb.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertEqual(fb.resolve_ffmpeg({}, base_dir=base), portable)

    def test_bundled_imageio_binary(self):
        fake = os.path.join(self.d, "bundled-ffmpeg")
        open(fake, "w").close()
        fake_mod = mock.MagicMock()
        fake_mod.get_ffmpeg_exe.return_value = fake
        with mock.patch.object(fb.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": fake_mod}):
            self.assertEqual(fb.resolve_ffmpeg({}), fake)

    def test_winget_links_symlink_found(self):
        """`winget install ffmpeg` puts a symlink into
        %LOCALAPPDATA%\Microsoft\WinGet\Links — but that PATH entry only
        reaches processes started AFTER the install. The resolver looks
        there directly, so a running-since-before app still finds it."""
        lad = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(lad, ignore_errors=True))
        link = os.path.join(lad, "Microsoft", "WinGet", "Links", "ffmpeg.exe")
        os.makedirs(os.path.dirname(link))
        open(link, "w").close()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": lad}), \
                mock.patch.object(fb.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertEqual(fb.resolve_ffmpeg({}), link,
                             "the winget Links symlink is found directly")

    def test_winget_gyan_package_bin_found(self):
        lad = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(lad, ignore_errors=True))
        exe = os.path.join(lad, "Microsoft", "WinGet", "Packages",
                           "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe",
                           "ffmpeg-7.1-full_build", "bin", "ffmpeg.exe")
        os.makedirs(os.path.dirname(exe))
        open(exe, "w").close()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": lad}), \
                mock.patch.object(fb.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertEqual(fb.resolve_ffmpeg({}), exe,
                             "the unpacked Gyan build is found by glob")

    def test_winget_candidates_lose_to_path(self):
        with mock.patch.object(fb.shutil, "which",
                               return_value="/usr/bin/ffmpeg"), \
                mock.patch.dict(os.environ,
                                {"LOCALAPPDATA": "/tmp/nowhere"}), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertEqual(fb.resolve_ffmpeg({}), "/usr/bin/ffmpeg",
                             "PATH wins over the winget fallbacks")

    def test_nothing_found_is_none(self):
        with mock.patch.object(fb.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": None}):
            self.assertIsNone(fb.resolve_ffmpeg({}, base_dir=self.d))

    def test_missing_message_is_actionable(self):
        msg = fb.missing_message()
        self.assertIn("ffmpeg_path", msg)
        self.assertIn("app.py", msg)
        self.assertIn("imageio-ffmpeg", msg)


class Consumers(unittest.TestCase):

    def test_zvuk_conversion_uses_the_resolver_path(self):
        fake = "/fake/ffmpeg"
        out = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(out, ignore_errors=True))
        final = os.path.join(out, "Song.mp3")

        def fake_run(cmd, **kw):
            self.assertEqual(cmd[0], fake, "the resolver path runs")
            open(final, "w").close()
            return mock.MagicMock(returncode=0)

        with mock.patch.object(zv_mod.ffmpeg_bin, "resolve_ffmpeg",
                               return_value=fake), \
                mock.patch.object(zv_mod.subprocess, "run",
                                  side_effect=fake_run):
            zv_mod._convert_to_mp3("/tmp/in.bin", out, "320", cfg={})
        self.assertTrue(os.path.exists(final))

    def test_zvuk_conversion_error_is_actionable(self):
        with mock.patch.object(zv_mod.ffmpeg_bin, "resolve_ffmpeg",
                               return_value=None):
            with self.assertRaises(RuntimeError) as cm:
                zv_mod._convert_to_mp3("/tmp/in.bin", tempfile.mkdtemp(),
                                       "320", cfg={})
        self.assertIn("ffmpeg_path", str(cm.exception))

    def test_yt_dlp_opts_get_ffmpeg_location(self):
        fake = "/fake/ffmpeg"
        with mock.patch.object(yt_mod.fb, "resolve_ffmpeg",
                               return_value=fake):
            opts = yt_mod._base_opts({})
        self.assertEqual(opts.get("ffmpeg_location"), fake,
                         "yt-dlp reads ffmpeg_location (the old «ffmpeg» "
                         "params key was silently ignored)")

    def test_yt_dlp_opts_without_ffmpeg_have_no_key(self):
        with mock.patch.object(yt_mod.fb, "resolve_ffmpeg",
                               return_value=None):
            opts = yt_mod._base_opts({})
        self.assertNotIn("ffmpeg_location", opts)


if __name__ == "__main__":
    unittest.main()
