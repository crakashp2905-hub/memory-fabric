"""`memorygovfabric` with no command at all: a getting-started message, not an argparse error."""

from __future__ import annotations

import contextlib
import io
import unittest

from memorygovfabric.cli import main


class TestGettingStarted(unittest.TestCase):
    def test_bare_invocation_succeeds_and_points_at_tour_demo_serve_mcp(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main([])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        for hint in ("tour", "demo", "serve", "mcp", "--help"):
            self.assertIn(hint, out)

    def test_opens_no_store(self) -> None:
        """No --db is given and no file should appear: cmd_getting_started() takes no fabric."""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    main([])
                self.assertEqual(os.listdir(tmp), [])
            finally:
                os.chdir(cwd)

    def test_help_and_a_real_argument_error_are_unaffected(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as caught:
            main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("usage: memorygovfabric", buf.getvalue())

        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            main(["bogus-command"])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("invalid choice", err.getvalue())


if __name__ == "__main__":
    unittest.main()
