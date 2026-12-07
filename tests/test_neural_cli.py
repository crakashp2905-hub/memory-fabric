"""NMO Phase VII/IX (checklist 9.2 CLI surface, 11.3 'extend doctor'): the standalone
memory-fabric-neural console script."""

from __future__ import annotations

import contextlib
import io
import unittest

from memory_fabric_neural.cli import main


class Doctor(unittest.TestCase):
    def test_doctor_reports_version_stability_and_capabilities(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["doctor"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("experimental", out)
        self.assertIn("mlp_post", out)
        self.assertIn("authority: none", out)

    def test_doctor_names_the_missing_tensor_runtime_honestly(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["doctor"])
        self.assertIn("NOT installed", buf.getvalue())


class Models(unittest.TestCase):
    def test_models_reports_no_registry_honestly_rather_than_fabricating_one(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["models"])
        self.assertEqual(code, 0)
        self.assertIn("No model registry is populated", buf.getvalue())


class ArgumentHandling(unittest.TestCase):
    def test_version_flag_exits_zero(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as caught:
            main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("memory-fabric-neural", buf.getvalue())

    def test_missing_command_is_a_usage_error(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            main([])
        self.assertEqual(caught.exception.code, 2)

    def test_unknown_command_is_a_usage_error(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            main(["bogus-command"])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
