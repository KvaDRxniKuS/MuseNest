"""Track verifier (0.5.63): the file must match what the library row
promises — readability, duration vs metadata, ID3 tags. Versioned stamps:
a passing file gets COMM «MuseNest-Verifier: v<N>» + a tree mark; a
VERIFIER_VERSION bump makes every old stamp stale (re-verify)."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import verifier as ver  # noqa: E402
from core import library as lib_mod  # noqa: E402


def _id3_file(tmp, name="song.mp3", artist=None, title=None):
    """A file mutagen's ID3 can open (ID3v2 header); tags written when
    given — the audio payload itself stays fake (duration is mocked)."""
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(b"ID3\x03\x00\x00" + b"\x00" * 8)   # ID3v2.3 header + padding
    if artist or title:
        from mutagen.id3 import ID3, TPE1, TIT2
        tags = ID3(path)
        if artist:
            tags.add(TPE1(encoding=3, text=artist))
        if title:
            tags.add(TIT2(encoding=3, text=title))
        tags.save(path)
    return path


class VerifyFile(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _with_duration(self, seconds):
        return mock.patch.object(lib_mod, "_audio_duration_seconds",
                                 return_value=seconds)

    def test_valid_song_passes(self):
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(211.0):
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertTrue(v["ok"])
        self.assertEqual(v["verifier"], ver.VERIFIER_VERSION)

    def test_concert_length_fails(self):
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(3600.0):
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "duration")

    def test_small_deviation_passes(self):
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(235.0):     # 25 s — radio edits differ
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertTrue(v["ok"])

    def test_exactly_30s_is_allowed(self):
        # «расхождение должно быть не больше 30с» — 30 включительно
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(240.0):     # 30 s exactly
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertTrue(v["ok"])

    def test_31s_is_rejected(self):
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(241.0):     # 31 s — too far off
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "duration")

    def test_podcast_length_metadata_fails_by_itself(self):
        f = _id3_file(self.tmp, artist="Altare", title="Episode")
        with self._with_duration(210.0):     # file «matches» — irrelevant
            v = ver.verify_file(f, 3600000, "Episode", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "metadata")

    def test_no_duration_expectation_still_passes(self):
        # metadata without duration: only tags are checked, file is trusted
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(3600.0):
            v = ver.verify_file(f, 0, "Shine", "Altare")
        self.assertTrue(v["ok"])

    def test_garbage_file_fails_as_unreadable(self):
        path = os.path.join(self.tmp, "garbage.mp3")
        with open(path, "wb") as f:
            f.write(b"mp3")   # no audio frames, no ID3 — mutagen sees None
        v = ver.verify_file(path, 210000, "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "unreadable")

    def test_every_failure_carries_a_human_detail(self):
        # «логи замены с указанием причины»: у каждого не-ок вердикта есть
        # человекочитаемое detail
        cases = []
        path = os.path.join(self.tmp, "g.mp3")
        with open(path, "wb") as f:
            f.write(b"mp3")
        cases.append((ver.verify_file(path, 210000, "Shine", "Altare"),
                      "unreadable"))
        cases.append((ver.verify_file(os.path.join(self.tmp, "no.mp3"),
                                      210000, "Shine", "Altare"), "missing"))
        id3f = _id3_file(self.tmp, artist="Altare", title="Shine")
        with self._with_duration(3600.0):
            cases.append((ver.verify_file(id3f, 210000, "Shine", "Altare"),
                          "duration"))
        with self._with_duration(210.0):
            cases.append((ver.verify_file(id3f, 3600000, "Shine", "Altare"),
                          "metadata"))
        badf = _id3_file(self.tmp, artist="Other", title="Shine")
        with self._with_duration(211.0):
            cases.append((ver.verify_file(badf, 210000, "Shine", "Altare"),
                          "tags"))
        for v, code in cases:
            self.assertFalse(v["ok"], code)
            self.assertEqual(v["code"], code)
            self.assertTrue(v["detail"],
                            "%s вердикт без объяснения: %r" % (code, v))

    def test_missing_file_fails(self):
        v = ver.verify_file(os.path.join(self.tmp, "nope.mp3"), 210000,
                            "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "missing")

    def test_wrong_artist_tag_fails(self):
        f = _id3_file(self.tmp, artist="Somebody Else", title="Shine")
        with self._with_duration(211.0):
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "tags")

    def test_wrong_title_tag_fails(self):
        f = _id3_file(self.tmp, artist="Altare", title="Different Song")
        with self._with_duration(211.0):
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertFalse(v["ok"])
        self.assertEqual(v["code"], "tags")

    def test_untagged_file_is_inconclusive_not_a_lie(self):
        # imported files may lack tags: the verifier passes them (the
        # tagger backfills at boot) instead of deleting user libraries
        f = _id3_file(self.tmp)
        with self._with_duration(211.0):
            v = ver.verify_file(f, 210000, "Shine", "Altare")
        self.assertTrue(v["ok"])


class Stamps(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_stamp_roundtrip(self):
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        self.assertIsNone(ver.read_stamp(f))
        self.assertTrue(ver.write_stamp(f))
        self.assertEqual(ver.read_stamp(f), ver.VERIFIER_VERSION)

    def test_garbage_stamps_fail_silently(self):
        path = os.path.join(self.tmp, "g.mp3")
        with open(path, "wb") as f:
            f.write(b"mp3")
        self.assertFalse(ver.write_stamp(path))
        self.assertIsNone(ver.read_stamp(path))

    def test_missing_file_has_no_stamp(self):
        self.assertIsNone(
            ver.read_stamp(os.path.join(self.tmp, "nope.mp3")))

    def test_version_bump_makes_stamps_stale(self):
        # the contract the repair stage relies on: old stamps != current
        # version -> re-verified; new stamps == version -> skipped
        f = _id3_file(self.tmp, artist="Altare", title="Shine")
        ver.write_stamp(f, version=1)
        self.assertEqual(ver.read_stamp(f), 1)
        if ver.VERIFIER_VERSION > 1:
            self.assertNotEqual(ver.read_stamp(f), ver.VERIFIER_VERSION)


if __name__ == "__main__":
    unittest.main()
