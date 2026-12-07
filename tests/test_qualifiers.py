"""Concerts and vocal-stripped uploads must not sneak into the library.

The matcher's stop-words (live, official, …) made a "(Live)" recording rank
IDENTICALLY to the studio track, and vocal-stripped uploads were only
rejected when the user blacklisted the exact word. A built-in qualifier
classifier now fixes both: karaoke/минус/instrumental are dropped outright,
live/концерт/cover/sped-up lose to any clean candidate (but remain a last
resort), and words that are part of the track/artist's own name are exempt.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import qualifiers as qual  # noqa: E402
from core import matcher as mat  # noqa: E402
from core import youtube as yt_mod  # noqa: E402


class Classifier(unittest.TestCase):

    def test_vocal_stripped_uploads_are_dropped(self):
        for title in ("Привычка (Karaoke Version)", "Привычка (Instrumental)",
                      "Три дня дождя — Привычка минус", "Song — No Vocal",
                      "Song (Backing Track)", "Привычка — минусовка"):
            self.assertEqual(qual.classify(
                title, "Привычка", "Три дня дождя"), "drop", title)

    def test_spoken_word_content_is_dropped(self):
        # 0.5.59: подкасты/интервью/аудиокниги не скачались как треки
        # («подкасты вместо Altare и FFH»)
        for title in ("Altare Podcast #12 — Best Music", "Эпизод: подкаст",
                      "Interview with Altare", "Интервью с артистом",
                      "Аудиокнига. Глава 1", "FFH audiobook chapter 2"):
            self.assertEqual(qual.classify(title, "Shine", "Altare"),
                             "drop", title)

    def test_radio_edit_is_not_spoken_word(self):
        # «radio edit» — легальный официальный микс, НЕ разговорный контент
        self.assertNotEqual(qual.classify(
            "Shine (Radio Edit)", "Shine", "Altare"), "drop")

    def test_performances_are_penalised(self):
        for title in ("MIRAJ — Basic Bitches (Live)",
                      "Три дня дождя — Привычка (Концерт в Москве)",
                      "Привычка (Cover by X)", "Привычка (sped up)",
                      "Привычка — acoustic session"):
            self.assertEqual(qual.classify(
                title, "Привычка", "Три дня дождя"), "penalty", title)

    def test_a_clean_title_is_clean(self):
        self.assertEqual(qual.classify(
            "Три дня дождя — Привычка", "Привычка", "Три дня дождя"), "")

    def test_own_names_are_not_qualifiers(self):
        # the band «Live», an artist «Минус», the song «Живая»
        self.assertEqual(qual.classify(
            "Live — Lightning Crashes", "Lightning Crashes", "Live"), "")
        self.assertEqual(qual.classify(
            "Минус — Песня", "Песня", "Минус"), "")
        self.assertEqual(qual.classify(
            "Группа — Живая", "Живая", "Группа"), "")


class ChannelZone(unittest.TestCase):

    def test_live_loses_to_the_clean_record_even_when_uploaded_first(self):
        # The exact scenario from the report: both score identically after
        # stop-word stripping — the penalty now decides.
        entries = [
            {"id": "live_first", "title": "Song (Live)", "duration": 190},
            {"id": "clean", "title": "Song", "duration": 180},
        ]

        class _FakeYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [dict(e) for e in entries]}

        saved = yt_mod.yt_dlp.YoutubeDL
        yt_mod.yt_dlp.YoutubeDL = _FakeYdl
        yt_mod.clear_channel_cache()
        try:
            res = yt_mod.search_in_channels(
                ["https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ"],
                "Song", "Miraj")
        finally:
            yt_mod.yt_dlp.YoutubeDL = saved
            yt_mod.clear_channel_cache()

        self.assertEqual(res[0]["id"], "clean",
                         "the studio record outranks the live one")
        self.assertIn("live_first", [r["id"] for r in res],
                      "it stays a last-resort candidate")

    def test_karaoke_never_enters_channel_results(self):
        entries = [
            {"id": "karaoke", "title": "Song (Karaoke Version)",
             "duration": 180},
            {"id": "minus", "title": "Song минус", "duration": 180},
            {"id": "clean", "title": "Song", "duration": 180},
        ]

        class _FakeYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [dict(e) for e in entries]}

        saved = yt_mod.yt_dlp.YoutubeDL
        yt_mod.yt_dlp.YoutubeDL = _FakeYdl
        yt_mod.clear_channel_cache()
        try:
            res = yt_mod.search_in_channels(
                ["https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ"],
                "Song", "Miraj")
        finally:
            yt_mod.yt_dlp.YoutubeDL = saved
            yt_mod.clear_channel_cache()

        self.assertEqual([r["id"] for r in res], ["clean"],
                         "vocal-stripped uploads are invisible to the zone")


class VersionPairing(unittest.TestCase):
    """«акустик — акустик, обычный — обычный»: the expected version comes
    from the track's own name + album, and pairing works both ways."""

    STUDIO = {"id": "studio", "title": "Три дня дождя — Привычка",
              "duration": 200}
    ACOUSTIC = {"id": "acoustic",
                "title": "Три дня дождя — Привычка (Acoustic)",
                "duration": 240}
    LIVE = {"id": "live", "title": "Три дня дождя — Привычка (Live)",
            "duration": 210}

    def test_expected_families_come_from_the_album_name(self):
        self.assertEqual(
            qual.expected_families("Привычка", "Акустика", "Три дня дождя"),
            {"acoustic"})
        self.assertEqual(
            qual.expected_families("Привычка", "Обычный альбом", "ТДД"),
            set())

    def test_acoustic_album_track_prefers_the_acoustic_upload(self):
        pool, err = mat.rank_matches(
            [self.STUDIO, self.ACOUSTIC, self.LIVE], 240000, "Привычка",
            "Три дня дождя", [], 15, True, album_name="Акустика")

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool],
                         ["acoustic", "studio", "live"],
                         "акустик — акустик; студия и live — запасные")

    def test_regular_album_track_prefers_the_studio_upload(self):
        pool, err = mat.rank_matches(
            [self.ACOUSTIC, self.STUDIO], 200000, "Привычка",
            "Три дня дождя", [], 15, True, album_name="Антология")

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["studio", "acoustic"])

    def test_the_acoustic_marker_in_the_track_name_counts_too(self):
        pool, err = mat.rank_matches(
            [self.STUDIO, self.ACOUSTIC], 240000, "Привычка (Acoustic)",
            "Три дня дождя", [], 15, True)

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["acoustic", "studio"])

    def test_duration_decides_inside_one_class(self):
        # Two acoustic uploads: the closer duration wins.
        near = dict(self.ACOUSTIC, id="acoustic_near", duration=241)
        far = dict(self.ACOUSTIC, id="acoustic_far", duration=300)
        pool, err = mat.rank_matches(
            [far, near], 240000, "Привычка", "Три дня дождя", [], 15, True,
            album_name="Акустика")

        self.assertIsNone(err)
        self.assertEqual([r["id"] for r in pool], ["acoustic_near",
                                                   "acoustic_far"])

    def test_the_zone_ranks_acoustic_first_for_acoustic_albums(self):
        entries = [
            {"id": "studio", "title": "Три дня дождя — Привычка",
             "duration": 200},
            {"id": "acoustic",
             "title": "Три дня дождя — Привычка (acoustic)",
             "duration": 240},
        ]

        class _FakeYdl:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [dict(e) for e in entries]}

        saved = yt_mod.yt_dlp.YoutubeDL
        yt_mod.yt_dlp.YoutubeDL = _FakeYdl
        yt_mod.clear_channel_cache()
        try:
            res = yt_mod.search_in_channels(
                ["https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ"],
                "Привычка", "Три дня дождя", album_name="Акустика")
        finally:
            yt_mod.yt_dlp.YoutubeDL = saved
            yt_mod.clear_channel_cache()

        self.assertEqual(res[0]["id"], "acoustic",
                         "the zone must pair the version to the album")


class GlobalMatcher(unittest.TestCase):

    def _rank(self, results, fallback=True):
        pool, err = mat.rank_matches(
            results, 180000, "Привычка", "Три дня дождя", [], 15, fallback)
        return [r["id"] for r in pool], err

    def test_the_clean_record_heads_the_pool(self):
        results = [
            {"id": "live", "title": "Привычка (Live)", "duration": 181},
            {"id": "clean", "title": "Привычка", "duration": 183},
        ]
        ids, err = self._rank(results)
        self.assertIsNone(err)
        self.assertEqual(ids, ["clean", "live"])

    def test_vocal_stripped_are_removed_entirely(self):
        results = [
            {"id": "karaoke", "title": "Привычка (Karaoke)", "duration": 180},
            {"id": "clean", "title": "Привычка", "duration": 180},
        ]
        ids, err = self._rank(results)
        self.assertIsNone(err)
        self.assertEqual(ids, ["clean"])

    def test_only_a_concert_exists_it_still_downloads(self):
        results = [
            {"id": "live", "title": "Привычка (Live)", "duration": 180},
        ]
        ids, err = self._rank(results)
        self.assertIsNone(err, "a last resort beats nothing at all")
        self.assertEqual(ids, ["live"])

    def test_penalty_beats_duration_closeness(self):
        # A live version 1 s off must NOT beat the studio one 4 s off.
        results = [
            {"id": "live", "title": "Привычка (Live)", "duration": 181},
            {"id": "clean", "title": "Привычка", "duration": 184},
        ]
        ids, err = self._rank(results)
        self.assertEqual(ids, ["clean", "live"])

    def test_find_best_match_takes_the_clean_head(self):
        best, err = mat.find_best_match(
            [{"id": "live", "title": "Привычка (Live)", "duration": 181},
             {"id": "clean", "title": "Привычка", "duration": 184}],
            184000, "Привычка", "Три дня дождя", [], 15, True)
        self.assertIsNone(err)
        self.assertEqual(best["id"], "clean")


if __name__ == "__main__":
    unittest.main()
