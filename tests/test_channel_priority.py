"""Artist-channel priority in the matcher (0.5.60).

«Пусть проверка ставит в приоритет видео с канала, совпадающего/похожего
на название артиста — чтобы исключить случаи, когда берётся первый
попавшийся видос, не доходя до оригинального»: inside the same penalty
class the official upload (channel named like the artist) floats above
random reuploads, even duration-closer ones. Word-boundary matching keeps
«Mano» away from «Manos de Piedra»."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import matcher as mat  # noqa: E402


def _res(vid, title, dur, channel=None):
    r = {"id": vid, "title": title, "duration": dur,
         "webpage_url": "https://www.youtube.com/watch?v=" + vid}
    if channel is not None:
        r["channel"] = channel
    return r


def _rank(results, track="Shine", artist="Altare", duration_ms=210000):
    pool, err = mat.rank_matches(results, duration_ms, track, artist,
                                 [], 15, False)
    return pool, err


class ChannelAffinity(unittest.TestCase):

    def test_artist_channel_names_match(self):
        for ch in ("Altare - Topic", "Altare Official", "AltareVEVO",
                   "Altare Music", "AltareFanClub"):
            self.assertTrue(mat._channel_affinity(ch, "altare", ["altare"]),
                             ch)
        self.assertTrue(mat._channel_affinity(
            "BadWolvesVEVO", "bad wolves", ["bad", "wolves"]))

    def test_embedded_names_do_not_match(self):
        # «Mano» must not match «Manos de Piedra» — word boundaries rule
        self.assertFalse(mat._channel_affinity(
            "Manos de Piedra", "mano", ["mano"]))
        # «Ten» is a word of its own; «often» is a different word entirely
        self.assertFalse(mat._channel_affinity(
            "Often Music", "ten", ["ten"]))
    def test_empty_channel_is_non_affine(self):
        self.assertFalse(mat._channel_affinity("", "altare", ["altare"]))
        self.assertFalse(mat._channel_affinity(None, "altare", ["altare"]))


class Ranking(unittest.TestCase):

    def test_official_channel_beats_closer_random_upload(self):
        # The case from the request: the random reupload is duration-closer
        # (1 s vs 8 s) but the official channel upload must win.
        pool, err = _rank([
            _res("r1", "Shine", 211, "Random Music Compilations"),
            _res("o1", "Shine", 218, "Altare - Topic"),
        ])
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "o1")

    def test_zone_results_without_channel_keep_the_old_order(self):
        # Results lacking the channel field (zone search / old shape) rank
        # purely by duration as before — the extra key is constant.
        pool, err = _rank([
            _res("a1", "Shine", 211),
            _res("a2", "Shine", 212),
        ])
        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["a1", "a2"])

    def test_all_affine_zone_results_still_rank_by_duration(self):
        pool, err = _rank([
            _res("z1", "Shine", 211, "Altare - Topic"),
            _res("z2", "Shine", 212, "Altare Official"),
        ])
        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["z1", "z2"])

    def test_penalty_still_dominates_channel(self):
        # A clean random upload beats a REMIX on the artist's channel
        # (penalty class comes first).
        pool, err = _rank([
            _res("mix1", "Shine (Remix)", 210, "Altare - Topic"),
            _res("cl1", "Shine", 214, "Random Compilations"),
        ])
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "cl1")

    def test_multi_word_artist_via_tokens(self):
        pool, err = _rank([
            _res("r1", "Warriors", 212, "Epic Music Zone"),
            _res("o1", "Warriors", 219, "Imagine Dragons Official"),
        ], track="Warriors", artist="Imagine Dragons")
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "o1")


if __name__ == "__main__":
    unittest.main()
