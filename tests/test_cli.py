from __future__ import annotations

import io
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from gnome_ext_guard.cli import build_parser, main
from tests.helpers import Sandbox, ego_payload


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_parser_allows_no_command_for_quick_start(self) -> None:
        args = build_parser().parse_args([])
        self.assertIsNone(args.command)

    def test_parser_accepts_documented_options(self) -> None:
        parser = build_parser()
        self.assertEqual(
            vars(parser.parse_args(["check", "--target", "52.1", "--json"])),
            {"command": "check", "target": "52.1", "json": True},
        )
        self.assertTrue(parser.parse_args(["guard", "--dry-run"]).dry_run)
        self.assertTrue(parser.parse_args(["sync", "--dry-run"]).dry_run)
        self.assertTrue(parser.parse_args(["snapshots", "--json"]).json)
        restore = parser.parse_args(["restore", "20261230T120000000000Z-aaaaaa", "--dry-run"])
        self.assertEqual(restore.snapshot, "20261230T120000000000Z-aaaaaa")
        self.assertTrue(restore.dry_run)

    def test_invalid_command_shows_next_command_hint(self) -> None:
        stderr = io.StringIO()
        with (
            unittest.mock.patch("sys.stderr", stderr),
            self.assertRaises(SystemExit) as context,
        ):
            build_parser().parse_args(["nope"])
        self.assertEqual(context.exception.code, 2)
        self.assertIn("Try 'gnome-ext-guard --help' for usage.", stderr.getvalue())
        self.assertIn("invalid choice", stderr.getvalue())

    def test_invalid_target_returns_two_without_traceback(self) -> None:
        code = main(["check", "--target", "not-a-version"], runtime=self.runtime)
        self.assertEqual(code, 2)
        self.assertIn(
            "gnome-ext-guard: error: invalid GNOME Shell version", self.sandbox.stderr.getvalue()
        )
        self.assertEqual(self.sandbox.stdout.getvalue(), "")

    def test_guard_without_target_or_pending_returns_two(self) -> None:
        code = main(["guard"], runtime=self.runtime)
        self.assertEqual(code, 2)
        self.assertIn("no pending gnome-shell upgrade", self.sandbox.stderr.getvalue())

    def test_restore_without_snapshots_returns_two(self) -> None:
        code = main(["restore"], runtime=self.runtime)
        self.assertEqual(code, 2)
        self.assertIn("no snapshots found", self.sandbox.stderr.getvalue())

    def test_sync_no_ledger_returns_zero(self) -> None:
        code = main(["sync"], runtime=self.runtime)
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.stdout.getvalue(), "No guarded extensions to sync.\n")

    def test_check_json_through_cli(self) -> None:
        self.sandbox.add_extension("ok@test", shell_versions=("51",), name="Okay")
        self.sandbox.set_enabled("ok@test")
        self.sandbox.ego.set_json("ok@test", ego_payload("ok@test", versions={"51": 2, "52": 3}))
        code = main(["check", "--json", "--target", "52"], runtime=self.runtime)
        self.assertEqual(code, 1)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["target"], {"family": "52", "source": "explicit"})
        self.assertEqual(payload["extensions"][0]["status"], "update_available")
        self.assertEqual(self.sandbox.stderr.getvalue(), "")

    def test_check_table_and_guard_dry_run_through_cli(self) -> None:
        self.sandbox.add_extension("bad@test", shell_versions=("51",), name="Bad")
        self.sandbox.set_enabled("bad@test")
        self.sandbox.ego.set_json("bad@test", ego_payload("bad@test", versions={"52": 9}))
        self.assertEqual(main(["check", "--target", "52"], runtime=self.runtime), 1)
        self.assertIn("update available", self.sandbox.stdout.getvalue())
        self.sandbox.reset_io()
        self.assertEqual(main(["guard", "--target", "52", "--dry-run"], runtime=self.runtime), 0)
        self.assertIn(
            "Would disable 1 enabled incompatible user extension", self.sandbox.stdout.getvalue()
        )


if __name__ == "__main__":
    unittest.main()
