"""templates/index.html structural integrity (0.5.58).

One stray </div> in the CENTER column (shipped in 0.5.47, noticed at
0.5.52) made every real browser close the artists <section> AND the whole
.layout grid early: the library tree («папки»), the black-list and the
activity panel fell out of the grid and rendered full-width UNDER the
settings column. CSS breakpoint tuning could never fix that — the DOM
itself was wrong. This test parses the template like HTML5 does (a
stray end tag closes ancestors) and pins the structure forever:
no tag mismatches, .layout holds exactly the 4 expected .col columns,
and the artists section still owns its inner blocks.
"""
import os
import sys
import unittest
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "templates", "index.html")

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr"}


class _StackParser(HTMLParser):
    """Close elements the way HTML5 does: an end tag closes every open
    element up to and including the matching one (a stray </div> kills
    enclosing <section>s). Mismatches are recorded, never guessed away."""

    def __init__(self):
        super().__init__()
        self.stack = []          # (tag, line)
        self.mismatches = []     # (tag, line, what happened)
        self.layout = None       # (depth, line)
        self.cols = []           # top-level sections inside .layout

    def handle_starttag(self, tag, attrs, _self_closing=False):
        cls = (dict(attrs).get("class") or "")
        if "layout" in cls.split() and self.layout is None:
            self.layout = (len(self.stack), self.getpos()[0])
        if self.layout is not None and len(self.stack) == self.layout[0] + 1 \
                and "col" in cls.split():
            self.cols.append((tag, cls, self.getpos()[0]))
        if tag not in VOID and not _self_closing:
            self.stack.append((tag, self.getpos()[0]))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs, _self_closing=True)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
            return
        match = next((i for i in range(len(self.stack) - 1, -1, -1)
                      if self.stack[i][0] == tag), None)
        if match is None:
            self.mismatches.append(
                (tag, self.getpos()[0], "no matching open tag"))
        else:
            swallowed = [t for t, _ in self.stack[match + 1:]]
            self.mismatches.append(
                (tag, self.getpos()[0],
                 "closes %d open element(s) early: %s"
                 % (len(swallowed), swallowed)))
            del self.stack[match:]


class TemplateStructure(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(TEMPLATE, encoding="utf-8") as f:
            cls.html = f.read()
        cls.parser = _StackParser()
        cls.parser.feed(cls.html)
        cls.parser.close()

    def test_no_misnested_tags(self):
        self.assertEqual(self.parser.mismatches, [],
                         "misnested tags break the DOM silently — fix the "
                         "open/close pairs in templates/index.html")
        self.assertEqual([t for t, _ in self.parser.stack], [],
                         "unclosed tags at EOF: %s" % (self.parser.stack,))

    def test_layout_grid_holds_exactly_four_columns(self):
        self.assertIsNotNone(self.parser.layout,
                             ".layout container is missing")
        self.assertEqual(len(self.parser.cols), 4,
                         ".layout must hold exactly 4 .col panels: "
                         "settings / artists / black-list / activity")
        self.assertEqual([(c[0], c[1]) for c in self.parser.cols],
                         [("section", "col"), ("section", "col"),
                          ("section", "col"),
                          ("section", "col col-activity")],
                         "unexpected column order/classes")

    def test_artists_section_keeps_its_inner_blocks(self):
        # The 0.5.47 regression: the library tree («папки») and the action
        # buttons fell OUT of the artists section into the page body.
        sec_start = self.html.index('<section class="col">\n      <h2>'
                                    '<span id="artistsTitle">')
        sec_end = self.html.index("</section>", sec_start)
        inner = self.html[sec_start:sec_end]
        for needle in ('id="libraryContainer"', 'id="artistSuggest"',
                       'id="targetFolder"', 'class="add-wrap"',
                       'id="ytLinkInput"'):
            self.assertIn(needle, inner,
                          "%s left the artists section — the layout will "
                          "fall apart again" % needle)


if __name__ == "__main__":
    unittest.main()
