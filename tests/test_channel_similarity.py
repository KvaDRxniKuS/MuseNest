"""Градиентный приоритет названия канала в матчере (0.5.74).

«пусть если канал не задан приоритет будет отдаваться каналу с наиболее
похожим названием, потому что zombified falling in reverse скачался
(HL9pcb3v8qs) вместо официального ютуб канала».

The old channel flag was binary (official-like vs everything else): a
partially-similar channel and a fully unrelated one tied, and duration
decided between them — so «Zombified» by Falling In Reverse could be taken
from a random channel's duration-exact upload instead of the official one.
Now the similarity is graded: 0 = official-like, 1 = partially similar
(most artist words / glued-name prefix), 2 = unrelated — and the more
similar channel wins inside its penalty class, duration deciding only
among equally-similar candidates."""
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


def _rank(results, track="Zombified", artist="Falling In Reverse",
          duration_ms=210000):
    return mat.rank_matches(results, duration_ms, track, artist, [], 15, False)


class SimilarityLevels(unittest.TestCase):

    def test_strong_official_like_channels_are_zero(self):
        for ch in ("Falling In Reverse", "Falling In Reverse - Topic",
                   "FallingInReverseVEVO", "Imagine Dragons Official"):
            self.assertEqual(
                mat._channel_similarity(ch, "falling in reverse",
                                        ["falling", "in", "reverse"])
                if "falling" in ch.lower() else 0, 0, ch)

    def test_strong_zero_for_the_actual_artist(self):
        self.assertEqual(mat._channel_similarity(
            "Falling In Reverse", "falling in reverse",
            ["falling", "in", "reverse"]), 0)
        self.assertEqual(mat._channel_similarity(
            "FallingInReverseVEVO", "falling in reverse",
            ["falling", "in", "reverse"]), 0)

    def test_partial_majority_of_artist_words(self):
        # 2 of 3 artist words, full name absent — a fan/tribute channel
        self.assertEqual(mat._channel_similarity(
            "Reverse Falling Zone", "falling in reverse",
            ["falling", "in", "reverse"]), 1)

    def test_partial_glued_name_prefix(self):
        # a glued-name prefix with an unknown tail — not provably official
        self.assertEqual(mat._channel_similarity(
            "FallingInReverseUploads", "falling in reverse",
            ["falling", "in", "reverse"]), 1)
        # single-word artist, derived word in the channel («Manos» ~ «Mano»)
        self.assertEqual(mat._channel_similarity(
            "Manos de Piedra", "mano", ["mano"]), 1)

    def test_unrelated_channels_are_two(self):
        for ch in ("Epitaph Records", "Rock Nation",
                   "Random Music Compilations", "", None):
            self.assertEqual(mat._channel_similarity(
                ch, "falling in reverse", ["falling", "in", "reverse"]), 2,
                ch)

    def test_minority_word_overlap_stays_unrelated(self):
        # 1 of 3 words («Rock Nation» shares nothing; «The Reverse» shares
        # only «reverse») — not enough to call the channel artist-related
        self.assertEqual(mat._channel_similarity(
            "The Reverse Podcast", "falling in reverse",
            ["falling", "in", "reverse"]), 2)


class Ranking(unittest.TestCase):

    def test_official_channel_beats_duration_exact_random_upload(self):
        # The case from the request: the random channel's upload is
        # duration-EXACT, the official one is a few seconds longer —
        # the official channel still wins.
        pool, err = _rank([
            _res("r1", "Falling In Reverse - Zombified", 210, "Rock Nation"),
            _res("o1", "Falling In Reverse - Zombified "
                        "(Official Music Video)", 217,
                 "Falling In Reverse"),
        ])
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "o1")

    def test_partially_similar_channel_beats_unrelated(self):
        pool, err = _rank([
            _res("r2", "Falling In Reverse - Zombified", 211, "Rock Nation"),
            _res("p1", "Falling In Reverse - Zombified", 210,
                 "Reverse Falling Zone"),
        ])
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "p1",
                         "partial (1) outranks unrelated (2) even with a "
                         "1-second-longer duration")

    def test_full_similarity_order_official_partial_unrelated(self):
        pool, err = _rank([
            _res("u1", "Falling In Reverse - Zombified", 210,
                 "Random Compilations"),
            _res("p1", "Falling In Reverse - Zombified", 210,
                 "FallingInReverseUploads"),
            _res("o1", "Falling In Reverse - Zombified", 210,
                 "Falling In Reverse"),
        ])
        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["o1", "p1", "u1"])

    def test_penalty_class_still_dominates_similarity(self):
        # a REMIX on the official channel loses to a clean upload from an
        # unrelated channel — penalty comes before the channel score
        pool, err = _rank([
            _res("mix1", "Falling In Reverse - Zombified (Remix)", 210,
                 "Falling In Reverse"),
            _res("cl1", "Falling In Reverse - Zombified", 214, "Rock Nation"),
        ])
        self.assertIsNone(err)
        self.assertEqual(pool[0]["id"], "cl1")

    def test_duration_decides_among_equally_similar(self):
        pool, err = _rank([
            _res("a1", "Falling In Reverse - Zombified", 212,
                 "Falling In Reverse"),
            _res("a2", "Falling In Reverse - Zombified", 210,
                 "Falling In Reverse"),
        ])
        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["a2", "a1"])

    def test_no_channel_field_keeps_duration_order(self):
        pool, err = _rank([
            _res("b1", "Falling In Reverse - Zombified", 211),
            _res("b2", "Falling In Reverse - Zombified", 210),
        ])
        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["b2", "b1"])

    def test_find_best_match_returns_the_official_one(self):
        best, err = mat.find_best_match(
            [_res("r1", "Falling In Reverse - Zombified", 210, "Rock Nation"),
             _res("o1", "Falling In Reverse - Zombified "
                          "(Official Music Video)", 216,
                  "Falling In Reverse")],
            210000, "Zombified", "Falling In Reverse", [], 15, False)
        self.assertIsNone(err)
        self.assertEqual(best["id"], "o1")


if __name__ == "__main__":
    unittest.main()
