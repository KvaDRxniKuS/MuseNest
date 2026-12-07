"""The running version must be visible in the UI without any JS.

A stale cached app.js could leave the version badge empty («v—»), so the
server bakes APP_VERSION into index.html itself: the badge shows the real
build even when JavaScript never runs.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jinja2  # noqa: E402

from core import config as cfg_mod  # noqa: E402

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(os.path.join(_ROOT, "templates")))


def _render(app_version):
    return _ENV.get_template("index.html").render(app_version=app_version)


class VersionBadge(unittest.TestCase):

    def test_the_badge_shows_the_server_side_version(self):
        html = _render(cfg_mod.APP_VERSION)
        m = re.search(r'id="appVersion"[^>]*>([^<]+)<', html)
        self.assertIsNotNone(m, "the badge element must exist in the page")
        self.assertEqual(m.group(1).strip(),
                         "v" + cfg_mod.APP_VERSION,
                         "the version is baked in without JS")

    def test_without_a_version_the_placeholder_stays(self):
        html = _render(None)
        m = re.search(r'id="appVersion"[^>]*>([^<]+)<', html)
        self.assertEqual(m.group(1).strip(), "v—")


if __name__ == "__main__":
    unittest.main()
