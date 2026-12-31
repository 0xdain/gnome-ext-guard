from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.cli import main
from gnome_ext_guard.commands.snapshots import SnapshotsOptions, run_snapshots
from gnome_ext_guard.errors import StateError
from tests.helpers import Sandbox


def guard_entry(uuid: str) -> dict[str, object]:
    return {
        "uuid": uuid,
        "name": uuid,
        "state": "disabled",
        "snapshot_id": "20261230T120000000000Z-aaaaaa",
        "target": "52",
        "since": "2026-12-30T12:00:00Z",
        "extension_version": "1",
        "origin": "guard",
    }


class SnapshotsCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def create_snapshot(self, kind: str = "guard", **overrides):
        params = {
            "kind": kind,
            "running": self.runtime.tools.running_shell(),
            "target_family": "52",
            "tools": self.runtime.tools,
            "ledger": {},
            "observed_enabled": set(),
        }
        params.update(overrides)
        return self.runtime.store.create_snapshot(**params)

    def test_empty_human_output_is_friendly_and_read_only(self) -> None:
        code = run_snapshots(self.runtime, SnapshotsOptions())
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("No snapshots saved yet.", output)
        self.assertIn("gnome-ext-guard guard --dry-run", output)
        self.assertIn("gnome-ext-guard guard\n", output)
        self.assertFalse((self.sandbox.state_home / "gnome-ext-guard").exists())

    def test_empty_json_output_is_stable(self) -> None:
        code = run_snapshots(self.runtime, SnapshotsOptions(json_output=True))
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(self.sandbox.stdout.getvalue()), {"schema_version": 1, "snapshots": []}
        )

    def test_lists_newest_first_with_kind_shell_and_counts(self) -> None:
        first = self.create_snapshot(
            kind="guard",
            target_family="52",
            ledger={"guarded@test": guard_entry("guarded@test")},
            observed_enabled={"a@test", "b@test", "c@test"},
            extensions=[],
        )
        self.sandbox.fake.dconf.enabled_raw = "@as []"
        second = self.create_snapshot(
            kind="pre-restore",
            target_family="51",
            ledger={},
            observed_enabled=set(),
        )
        self.assertLess(first.id, second.id)

        code = run_snapshots(self.runtime, SnapshotsOptions())
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Saved snapshots (2 snapshots, newest first):", output)
        self.assertIn("SNAPSHOT ID", output)
        self.assertLess(output.index(second.id), output.index(first.id))
        self.assertIn("pre-restore", output)
        self.assertIn("2026-12-30", output)
        self.assertIn("Restore one with: gnome-ext-guard restore <snapshot-id>", output)
        self.assertIn("Preview first with: gnome-ext-guard restore <snapshot-id> --dry-run", output)
        first_line = next(line for line in output.splitlines() if line.startswith(first.id))
        second_line = next(line for line in output.splitlines() if line.startswith(second.id))
        self.assertRegex(first_line, r"guard\s+51\.2\s+3\s+1\s+2026-12-30 12:00:0\d UTC")
        self.assertRegex(second_line, r"pre-restore\s+51\.2\s+0\s+0\s+2026-12-30 12:00:0\d UTC")

    def test_json_contains_expected_fields_and_order(self) -> None:
        first = self.create_snapshot(
            kind="guard",
            ledger={"guarded@test": guard_entry("guarded@test")},
            observed_enabled={"a@test", "b@test"},
        )
        second = self.create_snapshot(kind="pre-restore", observed_enabled=set())

        code = main(["snapshots", "--json"], runtime=self.runtime)
        self.assertEqual(code, 0)
        payload = json.loads(self.sandbox.stdout.getvalue())
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual([row["id"] for row in payload["snapshots"]], [second.id, first.id])
        self.assertEqual(
            set(payload["snapshots"][0]),
            {"id", "created_at", "kind", "running_version", "target_family", "enabled", "guarded"},
        )
        newest, oldest = payload["snapshots"]
        self.assertEqual(
            (newest["kind"], newest["enabled"], newest["guarded"]),
            ("pre-restore", 0, 0),
        )
        self.assertEqual(
            (oldest["kind"], oldest["enabled"], oldest["guarded"]),
            ("guard", 2, 1),
        )
        self.assertEqual(oldest["running_version"], "51.2")
        self.assertEqual(oldest["target_family"], "52")

    def test_defaults_to_enabled_list_when_observed_state_is_missing(self) -> None:
        snapshot = self.create_snapshot(observed_enabled=None)
        code = run_snapshots(self.runtime, SnapshotsOptions(json_output=True))
        self.assertEqual(code, 0)
        row = json.loads(self.sandbox.stdout.getvalue())["snapshots"][0]
        self.assertEqual(row["id"], snapshot.id)
        self.assertEqual(row["enabled"], 1)  # FakeDconf's default explicit enabled list

    def test_corrupt_snapshot_is_reported_as_state_error(self) -> None:
        snapshot = self.create_snapshot()
        (self.runtime.store.snapshots_dir / snapshot.id / "extensions.dconf").write_text("tampered")
        with self.assertRaises(StateError):
            run_snapshots(self.runtime, SnapshotsOptions())
        code = main(["snapshots"], runtime=self.runtime)
        self.assertEqual(code, 2)
        self.assertIn("corrupt", self.sandbox.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
