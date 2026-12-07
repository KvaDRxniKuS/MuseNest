"""Beta branch resolution (0.5.55): the in-app updater must pick the branch
whose last commit is the newest — the same by-date rule start.py uses at
boot. The previous implementation picked «the first non-default branch of
the alphabetical list» and let main overwrite the choice unconditionally,
so on beta the app ALWAYS resolved main (0.5.50): the check said
«актуальна» and the force button re-installed the old main zip while
run.bat kept pulling the real tip."""
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import updater as upd  # noqa: E402

ARENA = "arena/6d250719-musenest"
SHA_ARENA = "f3718e49a6cda778aa81ebd72f1b61c537078c89"
SHA_MAIN = "7b99d7330a3da7476bcac4bad89876c8eef4b400"

D_ARENA = datetime(2026, 12, 7, 12, 0)
D_MAIN_OLD = datetime(2026, 11, 20, 9, 0)


def _branches():
    return [
        {"name": ARENA, "commit": {"sha": SHA_ARENA}},
        {"name": "main", "commit": {"sha": SHA_MAIN}},
    ]


def _fake_http(branch_first, arena_date=D_ARENA.isoformat()+"Z",
               main_date=D_MAIN_OLD.isoformat()+"Z"):
    """_http_get stub serving the branches list and per-commit dates."""
    def get(url, timeout=20):
        if "/branches" in url:
            return __import__("json").dumps(_branches()).encode()
        if SHA_ARENA in url:
            return __import__("json").dumps(
                {"commit": {"committer": {"date": arena_date}}}).encode()
        if SHA_MAIN in url:
            return __import__("json").dumps(
                {"commit": {"committer": {"date": main_date}}}).encode()
        raise AssertionError("unexpected url " + url)
    return get


class NewestBranchByDate(unittest.TestCase):

    def test_newer_arena_branch_wins_over_main(self):
        with mock.patch.object(upd, "_http_get", side_effect=_fake_http(True)):
            self.assertEqual(upd.newest_branch(), ARENA)

    def test_newer_main_is_kept(self):
        future = datetime(2027, 1, 1).isoformat() + "Z"
        with mock.patch.object(upd, "_http_get",
                               side_effect=_fake_http(True,
                                                      main_date=future)):
            self.assertEqual(upd.newest_branch(), "main")

    def test_equal_dates_prefer_non_default(self):
        same = D_ARENA.isoformat() + "Z"
        with mock.patch.object(upd, "_http_get",
                               side_effect=_fake_http(True,
                                                      main_date=same)):
            self.assertEqual(upd.newest_branch(), ARENA)

    def test_commit_error_dates_are_ignored(self):
        # arena's commit lookup fails (date = datetime.min): main keeps the
        # crown instead of the old code's blind «first non-default».
        import json as _json
        from urllib.error import HTTPError

        def get(url, timeout=20):
            if "/branches" in url:
                return _json.dumps(_branches()).encode()
            if SHA_ARENA in url:
                raise HTTPError(url, 500, "boom", {}, None)
            if SHA_MAIN in url:
                return _json.dumps(
                    {"commit": {"committer": {"date":
                                              D_MAIN_OLD.isoformat()+"Z"}}}
                ).encode()
            raise AssertionError("unexpected url " + url)

        with mock.patch.object(upd, "_http_get", side_effect=get):
            self.assertEqual(upd.newest_branch(), "main")

    def test_api_outage_falls_back_to_default(self):
        from urllib.error import URLError
        with mock.patch.object(upd, "_http_get",
                               side_effect=URLError("network down")):
            self.assertEqual(upd.resolve_branch(), "main",
                             "an API outage must degrade to main, not raise")


if __name__ == "__main__":
    unittest.main()
