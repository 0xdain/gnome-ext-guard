from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.errors import PreflightError
from gnome_ext_guard.system import ENABLED_KEY, VERSION_VALIDATION_KEY, SystemTools
from tests.helpers import Sandbox, ScriptedRunner, completed


class SystemToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.tools = SystemTools(self.sandbox.runner, which=self.sandbox.which)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_running_shell_uses_gnome_shell(self) -> None:
        self.sandbox.fake.shell_version = "52.1"
        version = self.tools.running_shell()
        self.assertEqual((version.display, version.family), ("52.1", "52"))

    def test_running_shell_falls_back_to_gnome_extensions(self) -> None:
        self.sandbox.fake.shell_version_rc = 1
        version = self.tools.running_shell()
        self.assertEqual(version.family, "51")
        self.assertIn(("gnome-extensions", "version"), self.sandbox.runner.commands())

    def test_running_shell_requires_a_command(self) -> None:
        tools = SystemTools(self.sandbox.runner, which=lambda _program: None)
        with self.assertRaises(PreflightError):
            tools.running_shell()

    def test_running_shell_reports_unparseable_output(self) -> None:
        self.sandbox.fake.shell_version_rc = 0
        self.sandbox.runner.handler = lambda argv, _input: completed(0, "no version here")
        with self.assertRaises(PreflightError) as context:
            self.tools.running_shell()
        self.assertIn("cannot determine", str(context.exception))

    def test_pacman_only_checked_when_installed(self) -> None:
        self.sandbox.fake.pacman_available = False
        result = self.tools.pacman_check()
        self.assertFalse(result.available)
        self.assertNotIn(("pacman", "-Qu"), self.sandbox.runner.commands())

    def test_pacman_no_updates_rc_one_is_not_an_error(self) -> None:
        result = self.tools.pacman_check()
        self.assertTrue(result.available)
        self.assertIsNone(result.error)
        self.assertEqual(result.updates, ())

    def test_pacman_reports_update_and_failure(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        result = self.tools.pacman_check()
        pending = result.shell_upgrade()
        assert pending is not None
        self.assertEqual(pending.target_family, "52")

        self.sandbox.fake.pacman_rc = 2
        self.sandbox.fake.pacman_stdout = ""
        self.sandbox.fake.pacman_stderr = "error: could not open file"
        failed = self.tools.pacman_check()
        self.assertTrue(failed.available)
        self.assertIn("could not open file", failed.error or "")

    def test_dconf_read_distinguishes_unset_empty_and_set(self) -> None:
        self.sandbox.fake.dconf.enabled_raw = None
        result, is_set, raw = self.tools.dconf_read(ENABLED_KEY)
        self.assertTrue(result.ok)
        self.assertFalse(is_set)
        self.assertEqual(raw, "")

        self.sandbox.fake.dconf.enabled_raw = "@as []"
        result, is_set, raw = self.tools.dconf_read(ENABLED_KEY)
        self.assertTrue(result.ok)
        self.assertTrue(is_set)
        self.assertEqual(raw, "@as []")

        result, _, _ = self.tools.dconf_read("/org/example/unknown")
        self.assertFalse(result.ok)

    def test_version_validation_reads_true_false_unset_and_typed_bool(self) -> None:
        default = self.tools.version_validation()
        self.assertFalse(default.disabled)
        self.assertIsNone(default.detail)
        self.assertIn(("dconf", "read", VERSION_VALIDATION_KEY), self.sandbox.runner.commands())

        for raw, expected in (
            ("true", True),
            ("@b true", True),
            ("false", False),
            ("@b false", False),
        ):
            with self.subTest(raw=raw):
                self.sandbox.fake.dconf.version_validation_raw = raw
                state = self.tools.version_validation()
                self.assertIs(state.disabled, expected)
                self.assertIsNone(state.detail)

    def test_version_validation_handles_read_errors_and_malformed_values(self) -> None:
        self.sandbox.fake.dconf.version_validation_raw = "maybe"
        malformed = self.tools.version_validation()
        self.assertIsNone(malformed.disabled)
        self.assertIn("unexpected value", malformed.detail or "")

        self.sandbox.fake.dconf.fail_read_keys_always.add(VERSION_VALIDATION_KEY)
        failed = self.tools.version_validation()
        self.assertIsNone(failed.disabled)
        self.assertIn("dconf read failed", failed.detail or "")

    def test_dconf_mutations_use_argument_arrays(self) -> None:
        self.assertTrue(self.tools.dconf_write(ENABLED_KEY, "['a@test']").ok)
        self.assertEqual(self.sandbox.fake.dconf.enabled_raw, "['a@test']")
        self.assertTrue(self.tools.dconf_reset(ENABLED_KEY).ok)
        self.assertIsNone(self.sandbox.fake.dconf.enabled_raw)
        self.assertTrue(self.tools.dconf_load("/org/gnome/shell/extensions/", "[/]\n").ok)
        self.assertTrue(self.tools.dconf_reset("/org/gnome/shell/extensions/", recursive=True).ok)
        commands = self.sandbox.runner.commands()
        self.assertIn(("dconf", "write", ENABLED_KEY, "['a@test']"), commands)
        self.assertIn(("dconf", "reset", "-f", "/org/gnome/shell/extensions/"), commands)

    def test_live_state_unions_enabled_and_active(self) -> None:
        def handler(argv, _input):
            if argv[1:] == ("list", "--enabled"):
                return completed(0, "enabled@test\n")
            if argv[1:] == ("list", "--active"):
                return completed(0, "active@test\n")
            return completed(1, stderr="unexpected")

        tools = SystemTools(ScriptedRunner(handler), which=lambda _program: "/usr/bin/tool")
        state = tools.live_state()
        self.assertTrue(state.available)
        self.assertEqual(state.enabled, frozenset({"enabled@test", "active@test"}))
        self.assertIsNone(state.detail)

    def test_live_state_tolerates_one_failing_listing(self) -> None:
        def handler(argv, _input):
            if argv[1:] == ("list", "--enabled"):
                return completed(0, "enabled@test\n")
            return completed(1, stderr="active listing failed")

        tools = SystemTools(ScriptedRunner(handler), which=lambda _program: "/usr/bin/tool")
        state = tools.live_state()
        self.assertTrue(state.available)
        self.assertEqual(state.enabled, frozenset({"enabled@test"}))
        self.assertIn("active listing failed", state.detail or "")

    def test_live_state_unavailable(self) -> None:
        self.sandbox.fake.live_available = False
        state = self.tools.live_state()
        self.assertFalse(state.available)
        self.assertIn("Shell not reachable", state.detail or "")

    def test_timeout_becomes_tool_error(self) -> None:
        def handler(_argv, _input):
            raise subprocess.TimeoutExpired(["gnome-extensions"], 20)

        tools = SystemTools(ScriptedRunner(handler), which=lambda _program: "/usr/bin/tool")
        result = tools.enable_extension("x@test")
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error or "")

    def test_enable_disable_call_expected_arguments(self) -> None:
        self.assertTrue(self.tools.enable_extension("x@test").ok)
        self.assertIn("x@test", self.sandbox.fake.enabled)
        self.assertTrue(self.tools.disable_extension("x@test").ok)
        self.assertNotIn("x@test", self.sandbox.fake.enabled)
        self.assertIn(("gnome-extensions", "disable", "x@test"), self.sandbox.runner.commands())


if __name__ == "__main__":
    unittest.main()
