"""Ссылка на YouTube артиста прямо при добавлении.

Any pasted YouTube link must become the artist's search zone at add-time:
channel links normalize in place, VIDEO links (watch / youtu.be / shorts)
resolve to their channel via one flat metadata fetch — cached like the
title fetcher. The endpoint /api/youtube/channel_from_video does both.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import youtube as yt_mod  # noqa: E402


def _fake_ydl(info):
    class _Ydl:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            return dict(info)
    return _Ydl


class VideoChannelFetch(unittest.TestCase):

    def setUp(self):
        yt_mod.clear_video_channel_cache()
        self._ydl = yt_mod.yt_dlp.YoutubeDL

    def tearDown(self):
        yt_mod.yt_dlp.YoutubeDL = self._ydl
        yt_mod.clear_video_channel_cache()

    def test_channel_id_becomes_the_canonical_channel_url(self):
        yt_mod.yt_dlp.YoutubeDL = _fake_ydl(
            {"channel_id": "UCp61iuJMfqfYTomVA50RlrQ"})
        self.assertEqual(
            yt_mod.fetch_video_channel("MEg-oqI9qmw"),
            "https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ")

    def test_uploader_url_falls_back_when_no_channel_id(self):
        yt_mod.yt_dlp.YoutubeDL = _fake_ydl(
            {"uploader_url": "https://www.youtube.com/@MaskedWolf"})
        self.assertEqual(yt_mod.fetch_video_channel("MEg-oqI9qmw"),
                         "https://www.youtube.com/@MaskedWolf")

    def test_the_result_is_cached(self):
        yt_mod.yt_dlp.YoutubeDL = _fake_ydl(
            {"channel_id": "UCp61iuJMfqfYTomVA50RlrQ"})
        first = yt_mod.fetch_video_channel("MEg-oqI9qmw")

        yt_mod.yt_dlp.YoutubeDL = _fake_ydl(
            {"channel_id": "UCwrongwrongwrongwrong0"})
        second = yt_mod.fetch_video_channel("MEg-oqI9qmw")

        self.assertEqual(first, second,
                         "the second call must come from the cache")

    def test_a_failure_is_cached_briefly_and_returns_none(self):
        class _Dead:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                raise RuntimeError("no network")

        yt_mod.yt_dlp.YoutubeDL = _Dead
        self.assertIsNone(yt_mod.fetch_video_channel("MEg-oqI9qmw"))

    def test_empty_id_is_none_without_network(self):
        self.assertIsNone(yt_mod.fetch_video_channel(""))


class LinkNormalize(unittest.TestCase):

    def test_channel_links_normalize_in_place(self):
        self.assertEqual(
            yt_mod.normalize_channel_input(
                "https://www.youtube.com/@MaskedWolf/videos"),
            "https://www.youtube.com/@MaskedWolf")
        self.assertEqual(
            yt_mod.normalize_channel_input(
                "https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ"),
            "https://www.youtube.com/channel/UCp61iuJMfqfYTomVA50RlrQ")

    def test_a_video_link_is_not_a_channel(self):
        self.assertIsNone(
            yt_mod.normalize_channel_input(
                "https://www.youtube.com/watch?v=MEg-oqI9qmw"),
            "video links must be RESOLVED (fetch_video_channel), not stored")


if __name__ == "__main__":
    unittest.main()
