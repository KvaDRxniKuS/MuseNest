"""Search-zone normalization (0.5.68): «с какого-то перепугу ссылка
[watch] … хотя явно указан артист [channel]».

A video watch URL saved into youtube_channels made the whole search zone
EMPTY (normalize_channel_input rejected it → search_in_channels saw no
channels). Now _artist_channels normalizes every entry at read time:
canonical channels stay, video links resolve to their channel once
(cached), garbage is dropped with a warning — the zone always consists
of real channel URLs."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import monitor  # noqa: E402
from core import youtube as yt_mod  # noqa: E402

CHANNEL = "https://www.youtube.com/channel/UCL--XzbPTDS6MIJvO5R97ZQ"


class ArtistChannelsNormalization(unittest.TestCase):

    def _cfg(self, channels):
        return {"artists": [{"name": "Altare",
                             "youtube_channels": channels}]}

    def test_canonical_channel_stays(self):
        out = monitor._artist_channels("Altare", self._cfg([CHANNEL]))
        self.assertEqual(out, [CHANNEL])

    def test_video_link_resolves_to_channel(self):
        with mock.patch.object(yt_mod, "fetch_video_channel",
                               return_value=CHANNEL) as fv:
            out = monitor._artist_channels(
                "Altare",
                self._cfg(["https://www.youtube.com/watch?v=uOCMPGgDo4Y"]))

        self.assertEqual(out, [CHANNEL])
        fv.assert_called_once_with("uOCMPGgDo4Y", mock.ANY)

    def test_bare_zvuk_or_garbage_is_dropped(self):
        out = monitor._artist_channels(
            "Altare", self._cfg(["hello", "zvuk-123", ""]))
        self.assertEqual(out, [])

    def test_string_entry_is_accepted(self):
        out = monitor._artist_channels("Altare", {"artists": [{
            "name": "Altare", "youtube_channels": CHANNEL}]})
        self.assertEqual(out, [CHANNEL])

    def test_deduplicated_after_normalization(self):
        out = monitor._artist_channels("Altare", self._cfg([
            CHANNEL,
            "https://www.youtube.com/channel/UCL--XzbPTDS6MIJvO5R97ZQ/videos",
        ]))
        self.assertEqual(out, [CHANNEL])

    def test_unresolvable_video_link_is_dropped_with_warning(self):
        with mock.patch.object(yt_mod, "fetch_video_channel",
                               return_value=None), \
                mock.patch.object(monitor.status, "log") as fake_log:
            out = monitor._artist_channels(
                "Altare",
                self._cfg(["https://www.youtube.com/watch?v=uOCMPGgDo4Y"]))

        self.assertEqual(out, [])
        warned = [c for c in fake_log.warning.call_args_list
                  if "не разрешена" in str(c)]
        self.assertTrue(warned, "непонятный пропуск должен быть объяснён")

    def test_unknown_artist_is_empty(self):
        self.assertEqual(monitor._artist_channels("Nope", self._cfg([])), [])

    def test_zone_links_reach_search_as_channels(self):
        # the contract search_in_channels relies on: every entry parses as
        # a channel (otherwise the whole zone silently empties)
        for ch in monitor._artist_channels("Altare", self._cfg([
                CHANNEL,
                "https://www.youtube.com/watch?v=uOCMPGgDo4Y"])):
            self.assertIsNotNone(yt_mod.normalize_channel_input(ch), ch)


if __name__ == "__main__":
    unittest.main()
