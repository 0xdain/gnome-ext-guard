from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.commands.check import CheckOptions, run_check
from gnome_ext_guard.ego import HttpResponse
from tests.helpers import Sandbox, ego_payload


class CheckCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def add(
        self,
        uuid: str,
        *,
        versions: tuple[str, ...],
        ego: dict[str, int] | None,
        enabled: bool = True,
        scope: str = "user",
        name: str | None = None,
    ) -> None:
        self.sandbox.add_extension(
            uuid, shell_versions=versions, name=name or uuid, scope=scope, version="3"
        )
        if ego is not None:
            self.sandbox.ego.set_json(uuid, ego_payload(uuid, versions=ego, name=name or uuid))
        if enabled:
            self.sandbox.fake.enabled.add(uuid)

    def test_pending_pacman_upgrade_json_and_findings(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1.1 -> 1:52.0-1\n"
        self.add("dash@test", versions=("51",), ego={"51": 111, "52": 112}, name="Dash")
        self.add("alpha@test", versions=("51",), ego={"51": 1}, name="Alpha")
        self.add("sys@test", versions=("51",), ego={"51": 2}, scope="system", name="System")
        self.add("manual@test", versions=("52",), ego=None, name="Manual")
        self.add("unknown@test", versions=(), ego={"52": 9}, name="Unknown")
        self.add("off@test", versions=("51",), ego={"51": 4}, enabled=False, name="Off")
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 1)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["running"], {"version": "51.2", "family": "51"})
        self.assertEqual(payload["target"], {"family": "52", "source": "pacman"})
        self.assertEqual(payload["pending_upgrade"]["target_family"], "52")
        self.assertFalse(payload["pacman"]["error"])
        rows = {item["uuid"]: item for item in payload["extensions"]}
        self.assertEqual(rows["dash@test"]["status"], "update_available")
        self.assertEqual(
            rows["dash@test"]["ego"],
            {"state": "compatible", "version": 112, "pk": 1112, "detail": None},
        )
        self.assertTrue(rows["dash@test"]["local_supports_target"] is False)
        self.assertEqual(rows["alpha@test"]["status"], "incompatible")
        self.assertEqual(rows["alpha@test"]["ego"]["state"], "incompatible")
        self.assertEqual(rows["sys@test"]["source"], "system")
        self.assertEqual(rows["sys@test"]["status"], "incompatible")
        self.assertEqual(rows["manual@test"]["status"], "compatible")
        self.assertEqual(rows["manual@test"]["ego"]["state"], "unlisted")
        self.assertEqual(rows["unknown@test"]["status"], "unknown")
        self.assertIsNone(rows["unknown@test"]["local_supports_target"])
        self.assertEqual(rows["off@test"]["status"], "incompatible")
        self.assertFalse(rows["off@test"]["enabled"])
        summary = payload["summary"]
        self.assertEqual((summary["total"], summary["user"], summary["system"]), (6, 5, 1))
        self.assertEqual(summary["findings"], 2)
        self.assertEqual(summary["update_available"], 1)
        self.assertEqual(summary["incompatible"], 3)
        self.assertEqual(payload["live_state"]["available"], True)

    def test_human_table_and_guard_hint(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        self.add("dash@test", versions=("51",), ego={"51": 111, "52": 112}, name="Dash to Dock")
        self.add("sys@test", versions=("51",), ego={"51": 1}, scope="system", name="System Ext")
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 1)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Running GNOME Shell: 51.2 (family 51)", output)
        self.assertIn("Pending gnome-shell upgrade: gnome-shell 1:51.2-1 -> 1:52.0-1", output)
        self.assertIn("Target: 52 (source: pacman -Qu)", output)
        self.assertIn("NAME", output)
        self.assertIn("Dash to Dock", output)
        self.assertIn("update available", output)
        self.assertIn("v112", output)
        self.assertIn("Action needed: 1 enabled user extension", output)
        self.assertIn("gnome-ext-guard guard --target 52 --dry-run", output)
        self.assertEqual(self.sandbox.stderr.getvalue(), "")

    def test_no_pending_defaults_to_running_and_healthy(self) -> None:
        self.add("ok@test", versions=("51", "52"), ego={"51": 5, "52": 6}, name="Okay")
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Target: 51 (source: running shell)", output)
        self.assertIn("No enabled user extension is known to need action for target 51.", output)

    def test_explicit_target_wins_over_pending_update(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        self.add("future@test", versions=("51", "52"), ego={"51": 1, "52": 2, "53": 3})
        code = run_check(self.runtime, CheckOptions(target="53.1", json_output=True))
        self.assertEqual(code, 1)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["target"], {"family": "53", "source": "explicit"})
        self.assertEqual(payload["pending_upgrade"]["target_family"], "52")
        self.assertEqual(payload["extensions"][0]["status"], "update_available")

    def test_pacman_missing_is_silent(self) -> None:
        self.sandbox.fake.pacman_available = False
        self.add("ok@test", versions=("51",), ego={"51": 5})
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["pacman"], {"available": False, "error": None})
        self.assertIsNone(payload["pending_upgrade"])
        self.assertEqual(self.sandbox.stderr.getvalue(), "")

    def test_pacman_failure_warns_but_does_not_fail_check(self) -> None:
        self.sandbox.fake.pacman_rc = 2
        self.sandbox.fake.pacman_stderr = "error: could not open file"
        self.add("ok@test", versions=("51",), ego={"51": 5})
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertTrue(payload["pacman"]["available"])
        self.assertIn("could not open file", payload["pacman"]["error"])
        self.assertEqual(payload["target"]["source"], "running")
        self.assertIn("warning: could not check pending upgrades", self.sandbox.stderr.getvalue())

    def test_unparseable_pending_version_falls_back_with_warning(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:future-1\n"
        self.add("ok@test", versions=("51",), ego={"51": 5})
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["target"]["source"], "running")
        self.assertIsNone(payload["pending_upgrade"]["target_family"])
        self.assertIn("could not derive a GNOME family", self.sandbox.stderr.getvalue())

    def test_api_failure_does_not_hide_local_results(self) -> None:
        self.sandbox.ego.set_response("local-ok@test", [HttpResponse(500, b"down")] * 4)
        self.sandbox.ego.set_response("local-bad@test", [HttpResponse(500, b"down")] * 4)
        self.add("local-ok@test", versions=("51", "52"), ego=None)
        self.add("local-bad@test", versions=("51",), ego=None)
        code = run_check(self.runtime, CheckOptions(target="52", json_output=True))
        self.assertEqual(code, 1)
        rows = {
            item["uuid"]: item for item in json.loads(self.sandbox.stdout.getvalue())["extensions"]
        }
        self.assertEqual(rows["local-ok@test"]["status"], "compatible")
        self.assertEqual(rows["local-ok@test"]["ego"]["state"], "unavailable")
        self.assertEqual(rows["local-bad@test"]["status"], "incompatible")
        self.assertEqual(rows["local-bad@test"]["ego"]["detail"], "HTTP 500")

    def test_live_state_unavailable_marks_enabled_unknown_and_keeps_finding(self) -> None:
        self.sandbox.fake.live_available = False
        self.add("bad@test", versions=("51",), ego={"51": 1})
        code = run_check(self.runtime, CheckOptions(target="52", json_output=True))
        self.assertEqual(code, 1)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertFalse(payload["live_state"]["available"])
        self.assertIsNone(payload["extensions"][0]["enabled"])
        self.assertEqual(payload["summary"]["findings"], 1)
        self.assertIn("live extension state is unavailable", self.sandbox.stderr.getvalue())

    def test_known_disabled_incompatible_user_extension_is_not_a_finding(self) -> None:
        self.add("off@test", versions=("51",), ego={"51": 1}, enabled=False)
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 0)
        self.assertIn(
            "No enabled user extension is known to need action", self.sandbox.stdout.getvalue()
        )

    def test_no_extensions_is_clean(self) -> None:
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 0)
        self.assertIn("No extensions found", self.sandbox.stdout.getvalue())
        self.assertEqual(self.sandbox.ego.urls, [])

    def test_version_validation_disabled_warns_in_human_output(self) -> None:
        self.sandbox.fake.dconf.version_validation_raw = "true"
        code = run_check(self.runtime, CheckOptions(target="52"))
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn(
            "Extension version validation: DISABLED "
            "(org.gnome.shell disable-extension-version-validation=true)",
            output,
        )
        self.assertIn(
            "warning: GNOME Shell extension version validation is disabled",
            self.sandbox.stderr.getvalue(),
        )
        self.assertIn(
            "still use each extension's installed metadata", self.sandbox.stderr.getvalue()
        )

    def test_version_validation_disabled_is_in_json_and_nonfatal(self) -> None:
        self.sandbox.fake.dconf.version_validation_raw = "true"
        self.add("ok@test", versions=("51", "52"), ego={"51": 5, "52": 6})
        code = run_check(self.runtime, CheckOptions(target="52", json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["version_validation"], {"disabled": True, "detail": None})
        self.assertIn("version validation is disabled", self.sandbox.stderr.getvalue())

    def test_version_validation_enabled_by_default(self) -> None:
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["version_validation"], {"disabled": False, "detail": None})
        self.assertNotIn("version validation is disabled", self.sandbox.stderr.getvalue())

        self.sandbox.reset_io()
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 0)
        self.assertIn("Extension version validation: enabled", self.sandbox.stdout.getvalue())

    def test_version_validation_unreadable_is_handled_gracefully(self) -> None:
        from gnome_ext_guard.system import VERSION_VALIDATION_KEY

        self.sandbox.fake.dconf.fail_read_keys_always.add(VERSION_VALIDATION_KEY)
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertIsNone(payload["version_validation"]["disabled"])
        self.assertIn("dconf read failed", payload["version_validation"]["detail"])
        self.assertNotIn("version validation is disabled", self.sandbox.stderr.getvalue())

        self.sandbox.reset_io()
        code = run_check(self.runtime, CheckOptions())
        self.assertEqual(code, 0)
        self.assertIn("Extension version validation: unknown", self.sandbox.stdout.getvalue())

    def test_guarded_marker_from_ledger_and_corrupt_ledger_warning(self) -> None:
        self.add("dash@test", versions=("51", "52"), ego={"51": 1, "52": 2})
        self.sandbox.store.save_ledger(
            {
                "dash@test": {
                    "uuid": "dash@test",
                    "name": "Dash",
                    "state": "disabled",
                    "snapshot_id": "20261230T120000000000Z-aaaaaa",
                    "target": "52",
                    "since": "2026-12-30T12:00:00Z",
                    "extension_version": "1",
                    "origin": "guard",
                }
            }
        )
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(self.sandbox.stdout.getvalue())["extensions"][0]["guarded"])

        self.sandbox.reset_io()
        self.sandbox.store.ledger_path.write_text("{broken")
        code = run_check(self.runtime, CheckOptions(json_output=True))
        self.assertEqual(code, 0)
        self.assertIn("could not read guard ledger", self.sandbox.stderr.getvalue())
        self.assertEqual(
            json.loads(self.sandbox.stdout.getvalue())["extensions"][0]["guarded"], False
        )

    def test_invalid_target_is_a_clean_usage_error(self) -> None:
        from gnome_ext_guard.errors import PreflightError

        with self.assertRaises(PreflightError):
            run_check(self.runtime, CheckOptions(target="not-a-version"))


if __name__ == "__main__":
    unittest.main()
