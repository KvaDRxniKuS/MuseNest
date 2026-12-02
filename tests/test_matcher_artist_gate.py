"""The matcher must never download a song by a different artist.

The reported case: for «Bad Wolves — Galactic Emotion №1. Mano» the search
returned «Masked Wolf — Astronaut In The Ocean» (2:32, clean title, duration
inside the tolerance window) and it WON, because when no candidate contained
the track name the matcher fell back to the whole result pool and duration
alone decided. Now candidates are tiered by title overlap: track + artist >
track > artist > neither, and «neither» is only downloadable when the user
explicitly enabled fallback_to_closest.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import matcher as mat  # noqa: E402

MASKED_WOLF = {"id": "MEg-oqI9qmw",
               "title": "Masked Wolf - Astronaut In The Ocean "
                        "(Official Music Video)",
               "duration": 152}


class WrongArtistGate(unittest.TestCase):

    def test_a_related_video_beats_the_unrelated_one(self):
        # The search returned garbage plus a real Bad Wolves upload (another
        # song, right artist): the artist-matching one must win.
        related = {"id": "bw1", "title": "Bad Wolves - Zodiac", "duration": 155}

        pool, err = mat.rank_matches(
            [MASKED_WOLF, related], 150000, "Galactic Emotion №1. Mano",
            "Bad Wolves", [], 15, False)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["bw1"],
                         "the unrelated video is dropped from the pool")

    def test_pure_garbage_is_refused_without_fallback(self):
        pool, err = mat.rank_matches(
            [MASKED_WOLF, dict(MASKED_WOLF, id="w2", duration=150)],
            150000, "Galactic Emotion №1. Mano", "Bad Wolves", [], 15, False)

        self.assertEqual((pool, err), ([], "ERR-6"),
                         "random duration-similar videos are not downloaded")

    def test_fallback_keeps_the_old_permissive_behavior(self):
        pool, err = mat.rank_matches(
            [MASKED_WOLF], 150000, "Galactic Emotion №1. Mano",
            "Bad Wolves", [], 15, True)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["MEg-oqI9qmw"])

    def test_wolf_is_not_bad_wolves(self):
        # «wolves» must not stem-match «wolf»: the shared token is zero, so
        # Masked Wolf stays in tier 3.
        tier = mat._overlap_tier(MASKED_WOLF["title"], "galactic emotion",
                                 ["galactic", "emotion"], "bad wolves",
                                 ["bad", "wolves"])
        self.assertEqual(tier, 3)

    def test_the_artist_half_rule(self):
        # At least half of the artist's words in the title count as a match.
        tier = mat._overlap_tier("Bad Wolves - Zodiac", "", [], "bad wolves",
                                 ["bad", "wolves"])
        self.assertEqual(tier, 2)
        tier = mat._overlap_tier("The Prodigy - Firestarter", "", [],
                                 "the prodigy", ["the", "prodigy"])
        self.assertEqual(tier, 2)

    def test_numbered_track_names_match_by_tokens(self):
        # «№1. Mano» matches «Mano» only with the digit present...
        tier = mat._overlap_tier("Mano (Song #1)", "", [], "bad wolves",
                                 ["bad", "wolves"])
        self.assertEqual(tier, 3)   # no artist -> not tier 0/2, name via... no
        tier = mat._overlap_tier("Mano (Song #1)", "№1. Mano", ["1", "mano"],
                                 "bad wolves", ["bad", "wolves"])
        self.assertEqual(tier, 1,
                         "token match: both «1» and «mano» in the title")
        tier = mat._overlap_tier("Bad Wolves — Mano (Official)", "№1. Mano",
                                 ["1", "mano"], "bad wolves",
                                 ["bad", "wolves"])
        self.assertEqual(tier, 2, "artist only: the digit «1» is absent")

    def test_zone_titles_without_the_artist_still_win_by_duration(self):
        # Artist's own channel uploads are titled with the track name only —
        # they must keep the old (penalty, duration) ordering among equals.
        a = {"id": "a", "title": "Привычка", "duration": 182}
        b = {"id": "b", "title": "Привычка (Official Audio)", "duration": 181}

        pool, err = mat.rank_matches(
            [a, b], 181000, "Привычка", "Три дня дождя", [], 15, False)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["b", "a"])

    def test_version_pairing_still_outranks_tier(self):
        # «обычный — обычный»: a live version by the right artist (tier 0)
        # must NOT beat the clean studio upload (tier 1, penalty 0).
        live = {"id": "live", "title": "Три дня дождя — Привычка (Live)",
                "duration": 181}
        clean = {"id": "clean", "title": "Привычка", "duration": 184}

        pool, err = mat.rank_matches(
            [live, clean], 184000, "Привычка", "Три дня дождя", [], 15, False)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["clean", "live"])

    def test_artist_is_a_final_tiebreaker_only(self):
        # Same penalty, same duration distance: the artist-present upload
        # goes first.
        same1 = {"id": "plain", "title": "Привычка", "duration": 180}
        same2 = {"id": "artist", "title": "Три дня дождя — Привычка",
                 "duration": 180}

        pool, err = mat.rank_matches(
            [same1, same2], 180000, "Привычка", "Три дня дождя", [], 15,
            False)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["artist", "plain"])


if __name__ == "__main__":
    unittest.main()
