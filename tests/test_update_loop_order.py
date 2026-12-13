"""The update thread must be started AFTER _update_loop is defined.

The startup block sat above the def: at import time the name didn't exist
yet, the thread start raised NameError («Failed to start the update loop:
name '_update_loop' is not defined») and auto-update silently never ticked.
Structural check, like the HTML ones: the first Thread(target=_update_loop)
line in app.py must come below the def line."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app.py")


class UpdateLoopOrder(unittest.TestCase):

    def test_thread_starts_after_the_def(self):
        src = open(APP, encoding="utf-8").read()
        def_line = None
        start_line = None
        for i, line in enumerate(src.splitlines(), 1):
            if def_line is None and re.match(r"def _update_loop\(", line):
                def_line = i
            if re.search(r"threading\.Thread\(target=_update_loop[,)]", line):
                start_line = i
        self.assertIsNotNone(def_line, "def _update_loop must exist")
        self.assertIsNotNone(start_line,
                             "the update thread must be started")
        self.assertGreater(
            start_line, def_line,
            "the Thread(target=_update_loop) start must come after the def — "
            "above it, the name doesn't exist yet and the start raises "
            "NameError (auto-update silently never ran)")

    def test_import_app_starts_no_nameerror(self):
        # actually import the app module: the broken order logged
        # «Failed to start the update loop» on every boot
        import io
        import contextlib
        import logging
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            logging.disable(logging.ERROR)
            try:
                import app as app_mod  # noqa: F401
            finally:
                logging.disable(logging.NOTSET)
        self.assertNotIn("update loop", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
