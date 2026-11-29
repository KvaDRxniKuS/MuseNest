"""The global YouTube search must not come back empty for tracks that exist.

The old search resolved EVERY result's full page (extract_flat=False, 20+
requests per search) — exactly where YouTube's bot-check turned entries into
None, so a search for an existing track reported «не найдено результатов».
The search is now FLAT (one page request); titles/urls are enough for the
matcher, the download fetches the full page anyway.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import youtube as yt_mod  # noqa: E402
from core import matcher as mat_mod  # noqa: E402

QUERY = "Три дня дождя Не стой на ветру"


class _FakeSearchYdl:
    """Captures the opts each search ran with; a scripted outcome per URL."""
    opts_history = []
    scripts = {}

    def __init__(self, opts):
        self._opts = dict(opts)
        _FakeSearchYdl.opts_history.append(self._opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        out = _FakeSearchYdl.scripts[url].pop(0)
        if isinstance(out, Exception):
            raise out
        return out


FLAT_RESULTS = {"entries": [
    {"id": "vid_hit", "title": "Три дня дождя — Не стой на ветру (official)",
     "url": "https://www.youtube.com/watch?v=vid_hit", "duration": 187},
    {"id": "vid_live", "title": "Три дня дождя — Не стой на ветру (Live)",
     "url": "https://www.youtube.com/watch?v=vid_live", "duration": None},
    {"id": None, "title": "eaten by the bot-check", "url": "https://x"},
]}


class YoutubeSearchFlat(unittest.TestCase):

    def setUp(self):
        self._saved_ydl = yt_mod.yt_dlp.YoutubeDL
        self._saved_sleep = yt_mod._interruptible_sleep
        yt_mod.yt_dlp.YoutubeDL = _FakeSearchYdl
        yt_mod._interruptible_sleep = lambda seconds: False   # retries: instant
        _FakeSearchYdl.opts_history = []
        _FakeSearchYdl.scripts = {}

    def tearDown(self):
        yt_mod.yt_dlp.YoutubeDL = self._saved_ydl
        yt_mod._interruptible_sleep = self._saved_sleep

    def _cfg(self):
        return {"search_delay_sec": 0.01}   # keep the gate instant in tests

    def test_the_search_is_flat(self):
        _FakeSearchYdl.scripts = {"ytsearch5:" + QUERY: [{"entries": []}]}
        yt_mod.search_youtube(QUERY, limit=5, cfg=self._cfg())

        self.assertTrue(_FakeSearchYdl.opts_history[-1]["extract_flat"] is True,
                        "search must not fully-resolve every result page")

    def test_flat_entries_are_shaped_like_full_ones(self):
        _FakeSearchYdl.scripts = {"ytsearch5:" + QUERY: [FLAT_RESULTS]}

        res = yt_mod.search_youtube(QUERY, limit=5, cfg=self._cfg())

        self.assertEqual(len(res), 2, "the None entry is dropped")
        hit = res[0]
        self.assertEqual(hit["id"], "vid_hit")
        self.assertEqual(hit["duration"], 187)
        self.assertEqual(hit["url"],
                         "https://www.youtube.com/watch?v=vid_hit")
        unknown = res[1]
        self.assertEqual(unknown["duration"], 0,
                         "a missing flat duration becomes 0 (unknown)")

    def test_eaten_entries_cannot_crash_the_search(self):
        _FakeSearchYdl.scripts = {
            "ytsearch5:" + QUERY: [{"entries": [None, None, {}]}]}

        res = yt_mod.search_youtube(QUERY, limit=5, cfg=self._cfg())

        self.assertEqual(res, [], "empty is empty — but no exception")

    def test_a_failed_attempt_is_retried(self):
        _FakeSearchYdl.scripts = {"ytsearch5:" + QUERY: [
            RuntimeError("Sign in to confirm you're not a bot"),
            FLAT_RESULTS,
        ]}

        res = yt_mod.search_youtube(QUERY, limit=5, cfg=self._cfg())

        self.assertEqual([r["id"] for r in res], ["vid_hit", "vid_live"])

    def test_the_matcher_consumes_flat_results(self):
        _FakeSearchYdl.scripts = {"ytsearch5:" + QUERY: [FLAT_RESULTS]}
        res = yt_mod.search_youtube(QUERY, limit=5, cfg=self._cfg())

        best, err = mat_mod.find_best_match(
            res, 187000, "Не стой на ветру", "Три дня дождя",
            [], 15, True)

        self.assertIsNone(err)
        self.assertEqual(best["id"], "vid_hit",
                         "the exact-title flat hit wins")


class YoutubeProxyChoice(unittest.TestCase):
    """«Прокси только для YouTube»: yt-dlp через WARP (socks5 на 40000),
    остальные источники — по общему прокси или напрямую."""

    def test_youtube_proxy_wins_over_the_global_one(self):
        opts = yt_mod._base_opts({"proxy": "http://global:1",
                                  "youtube_proxy": "socks5://127.0.0.1:40000"})

        self.assertEqual(opts["proxy"], "socks5h://127.0.0.1:40000",
                         "socks5h: DNS must be resolved BY the proxy — "
                         "the local resolver is the blocked one")

    def test_without_youtube_proxy_the_global_one_is_used(self):
        opts = yt_mod._base_opts({"proxy": "http://global:1"})

        self.assertEqual(opts["proxy"], "http://global:1")

    def test_no_proxy_at_all(self):
        opts = yt_mod._base_opts({})

        self.assertNotIn("proxy", opts)


class FriendlyProbeErrors(unittest.TestCase):
    """The check page speaks human, not yt-dlp stack traces: DNS failure
    points at the network block and the WARP proxy recipe."""

    def test_dns_failure_without_a_proxy_names_the_recipe(self):
        msg = yt_mod._friendly_probe_error(RuntimeError(
            "Unable to download API page: HTTPSConnection(host='www.youtube.com', "
            "port=443): Failed to resolve 'www.youtube.com' "
            "([Errno 11001] getaddrinfo failed)"), {})

        self.assertIn("DNS", msg)
        self.assertIn("warp-cli mode proxy", msg)
        self.assertIn("Прокси только для YouTube", msg)

    def test_dns_failure_with_a_set_proxy_points_at_warp(self):
        msg = yt_mod._friendly_probe_error(RuntimeError(
            "Failed to resolve 'www.youtube.com' (getaddrinfo failed)"),
            {"youtube_proxy": "socks5://127.0.0.1:40000"})

        self.assertIn("не работает", msg)
        self.assertIn("warp-cli status", msg)

    def test_connection_refused_points_at_the_proxy_process(self):
        msg = yt_mod._friendly_probe_error(RuntimeError(
            "HTTPSConnection(host='127.0.0.1', port=40000): Connection refused"),
            {"youtube_proxy": "socks5://127.0.0.1:40000"})

        self.assertIn("Прокси не отвечает", msg)
        self.assertIn("warp-cli status", msg)

    def test_bot_check_points_at_cookies(self):
        msg = yt_mod._friendly_probe_error(RuntimeError(
            "Sign in to confirm you're not a bot"), {})

        self.assertIn("cookies", msg.lower())


class _ProbeYdl:
    """Scripted yt-dlp for downloader_check: per-proxy-URL outcome."""
    outcomes = {}
    seen_opts = []

    def __init__(self, opts):
        self._opts = opts
        _ProbeYdl.seen_opts.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def download(self, urls):
        proxy = (self._opts.get("proxy") or "no-proxy")
        out = self._opts.get("outtmpl", "")
        outcome = _ProbeYdl.outcomes.get(proxy)
        if isinstance(outcome, Exception):
            raise outcome
        import os as _os
        _os.makedirs(_os.path.dirname(out), exist_ok=True)
        with open(out.replace("%(ext)s", "mp3"), "wb") as f:
            f.write(b"\xff\xfb\x90\x00" + b"\x00" * 400)
        return 0


class ProxySchemeFallback(unittest.TestCase):
    """MASQUE-based WARP proxies often refuse hostname resolution (socks5h
    fails) while plain socks5 works. The check tries every scheme and the
    working one gets pinned for downloads."""

    def setUp(self):
        self._saved_ydl = yt_mod.yt_dlp.YoutubeDL
        yt_mod.yt_dlp.YoutubeDL = _ProbeYdl
        _ProbeYdl.outcomes = {}
        _ProbeYdl.seen_opts = []

    def tearDown(self):
        yt_mod.yt_dlp.YoutubeDL = self._saved_ydl

    def test_socks5h_failure_falls_back_to_plain_socks5(self):
        _ProbeYdl.outcomes = {
            "socks5h://127.0.0.1:40000": RuntimeError(
                "Unable to connect to proxy: hostname resolution refused"),
            "socks5://127.0.0.1:40000": None,   # works
        }

        info = yt_mod.downloader_check(
            {"downloader": "youtube",
             "youtube_proxy": "socks5://127.0.0.1:40000"}, timeout=30)

        self.assertTrue(info["test"]["ok"], "plain socks5 must win")
        self.assertEqual(info["proxy_used"], "socks5://127.0.0.1:40000")
        self.assertIn("socks5", info["test"]["message"])
        proxies = [o.get("proxy") for o in _ProbeYdl.seen_opts]
        self.assertEqual(proxies, ["socks5h://127.0.0.1:40000",
                                   "socks5://127.0.0.1:40000"],
                         "socks5h is tried first, plain socks5 second")

    def test_both_schemes_dead_names_masque(self):
        _ProbeYdl.outcomes = {
            "socks5h://127.0.0.1:40000": RuntimeError("proxy refuses"),
            "socks5://127.0.0.1:40000": RuntimeError("proxy refuses"),
        }

        info = yt_mod.downloader_check(
            {"downloader": "youtube",
             "youtube_proxy": "socks5://127.0.0.1:40000"}, timeout=30)

        self.assertFalse(info["test"]["ok"])
        self.assertIn("MASQUE", info["test"]["message"])
        self.assertIn("warp-cli tunnel protocol set WireGuard",
                      info["test"]["message"])

    def test_a_pinned_scheme_is_not_second_guessed(self):
        _ProbeYdl.outcomes = {"socks5://127.0.0.1:40000": None}

        info = yt_mod.downloader_check(
            {"downloader": "youtube", "youtube_proxy": "socks5://127.0.0.1:40000",
             "youtube_proxy_scheme": "socks5"}, timeout=30)

        self.assertTrue(info["test"]["ok"])
        proxies = [o.get("proxy") for o in _ProbeYdl.seen_opts]
        self.assertEqual(proxies, ["socks5://127.0.0.1:40000"],
                         "the pinned scheme is used as-is, one attempt")

    def test_the_effective_url_honours_the_scheme(self):
        self.assertEqual(yt_mod._yt_proxy_url(
            {"youtube_proxy": "socks5://h:1"}), "socks5h://h:1")
        self.assertEqual(yt_mod._yt_proxy_url(
            {"youtube_proxy": "socks5://h:1", "youtube_proxy_scheme": "socks5"}),
            "socks5://h:1")
        self.assertEqual(yt_mod._yt_proxy_url(
            {"youtube_proxy": "socks5://h:1", "youtube_proxy_scheme": "socks5h"}),
            "socks5h://h:1")
        self.assertEqual(yt_mod._proxy_variants("socks5://h:1"),
                         ["socks5h://h:1", "socks5://h:1"])


if __name__ == "__main__":
    unittest.main()
