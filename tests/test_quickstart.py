from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gnome_ext_guard.cli import main
from gnome_ext_guard.errors import PreflightError
from tests.helpers import Sandbox


class QuickStartTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_no_arguments_shows_running_environment_and_main_commands(self) -> None:
        self.sandbox.add_extension("one@test", name="One")
        self.sandbox.add_extension("two@test", name="Two")
        self.sandbox.add_extension("three@test", name="Three", scope="system")
        self.sandbox.set_enabled("one@test", "two@test")

        code = main([], runtime=self.runtime)
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("gnome-ext-guard 1.0.0", output)
        self.assertIn("GNOME Shell 51.2 (family 51)", output)
        self.assertIn("3 extensions installed, 2 enabled", output)
        self.assertIn("gnome-ext-guard check", output)
        self.assertIn("gnome-ext-guard guard --dry-run", output)
        self.assertIn("gnome-ext-guard sync", output)
        self.assertIn("gnome-ext-guard snapshots", output)
        self.assertIn("gnome-ext-guard restore --dry-run", output)
        self.assertIn("gnome-ext-guard <command> --help", output)
        self.assertEqual(self.sandbox.stderr.getvalue(), "")
        # Quick start is strictly read-only and offline.
        self.assertFalse((self.sandbox.state_home / "gnome-ext-guard").exists())
        self.assertEqual(self.sandbox.ego.urls, [])
        self.assertEqual(self.sandbox.fake.enabled, {"one@test", "two@test"})
        self.assertNotIn(
            ("gnome-extensions", "disable", "one@test"), self.sandbox.runner.commands()
        )

    def test_counts_extensions_even_when_live_state_is_unavailable(self) -> None:
        self.sandbox.add_extension("one@test")
        self.sandbox.add_extension("two@test")
        self.sandbox.fake.live_available = False
        code = main([], runtime=self.runtime)
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("2 extensions installed\n", output)
        self.assertNotIn("enabled\n", output.split("Three commands", 1)[0].replace("paused", ""))

    def test_handles_missing_gnome_shell_gracefully(self) -> None:
        self.sandbox.add_extension("one@test")
        with mock.patch.object(
            self.runtime.tools,
            "running_shell",
            side_effect=PreflightError("no gnome-shell found"),
        ):
            code = main([], runtime=self.runtime)
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("GNOME Shell: not detected", output)
        self.assertIn("1 extension installed", output)
        self.assertNotIn("Traceback", self.sandbox.stderr.getvalue())

    def test_color_mode_keeps_command_descriptions_aligned(self) -> None:
        runtime = self.sandbox.runtime(color=True)
        code = main([], runtime=runtime)
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("\x1b[1mgnome-ext-guard 1.0.0\x1b[0m", output)
        self.assertIn("\x1b[36mgnome-ext-guard check", output)
        check_line = next(line for line in output.splitlines() if "see what works" in line)
        self.assertIn("gnome-ext-guard check", check_line)
        self.assertIn("see what works", check_line)


if __name__ == "__main__":
    unittest.main()
