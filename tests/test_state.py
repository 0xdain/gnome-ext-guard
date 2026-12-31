from __future__ import annotations

import json
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gnome_ext_guard.errors import StateError
from gnome_ext_guard.models import ShellVersion
from gnome_ext_guard.state import StateStore, count_dconf_keys, isoformat_z, validate_ledger
from gnome_ext_guard.system import SystemTools
from tests.helpers import Sandbox, ScriptedRunner, completed


def make_entry(uuid: str = "one@test", **overrides) -> dict[str, object]:
    entry: dict[str, object] = {
        "uuid": uuid,
        "name": "One",
        "state": "disabled",
        "snapshot_id": "20261230T120000000000Z-aaaaaa",
        "target": "52",
        "since": "2026-12-30T12:00:00Z",
        "extension_version": "1",
        "origin": "guard",
    }
    entry.update(overrides)
    return entry


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.store = self.sandbox.store

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_ledger_is_empty(self) -> None:
        self.assertEqual(self.store.load_ledger(), {})

    def test_round_trip_permissions_and_normalization(self) -> None:
        entry = make_entry()
        entry.pop("origin")
        self.store.save_ledger({"one@test": entry})
        loaded = self.store.load_ledger()
        self.assertEqual(loaded["one@test"]["origin"], "guard")
        self.assertEqual(loaded["one@test"]["target"], "52")
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.store.ledger_path.stat().st_mode), 0o600)
        raw = json.loads(self.store.ledger_path.read_text())
        self.assertEqual(raw["schema_version"], 1)

    def test_invalid_ledgers_raise(self) -> None:
        self.store._ensure_root()
        bad_documents = [
            "not json",
            json.dumps({"schema_version": 2, "entries": {}}),
            json.dumps({"schema_version": 1, "entries": []}),
            json.dumps({"schema_version": 1, "entries": {"one@test": make_entry("other@test")}}),
            json.dumps({"schema_version": 1, "entries": {"one@test": make_entry(state="weird")}}),
            json.dumps({"schema_version": 1, "entries": {"one@test": make_entry(origin="other")}}),
        ]
        for text in bad_documents:
            with self.subTest(text=text):
                self.store.ledger_path.write_text(text)
                with self.assertRaises(StateError):
                    self.store.load_ledger()

    def test_validate_ledger_reports_source(self) -> None:
        with self.assertRaises(StateError) as context:
            validate_ledger({"schema_version": 1, "entries": {"x": {}}}, "custom source")
        self.assertIn("custom source", str(context.exception))

    def test_lock_is_non_blocking_and_released(self) -> None:
        with self.store.lock():
            with self.assertRaises(StateError) as context, self.store.lock():
                pass
            self.assertIn("already running", str(context.exception))
        with self.store.lock():
            pass

    def test_symlinked_root_is_rejected(self) -> None:
        target = Path(self.temp.name) / "actual"
        target.mkdir()
        link = Path(self.temp.name) / "linked-state"
        link.symlink_to(target, target_is_directory=True)
        store = StateStore(link)
        with self.assertRaises(StateError):
            store.save_ledger({})


class SnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()
        self.store = self.runtime.store
        self.tools = self.runtime.tools
        self.shell = ShellVersion("51.2", "51")
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='24h'\n"
        self.sandbox.fake.dconf.enabled_raw = "['one@test', 'two@test']"
        self.sandbox.fake.dconf.disabled_raw = None
        self.sandbox.add_extension("one@test", name="One", version="4")
        from gnome_ext_guard.extensions import discover_extensions

        self.ext = discover_extensions(self.sandbox.env)[0]

    def tearDown(self) -> None:
        self.temp.cleanup()

    def create(self, **overrides):
        params = {
            "kind": "guard",
            "running": self.shell,
            "target_family": "52",
            "tools": self.tools,
            "ledger": {"guarded@test": make_entry("guarded@test")},
            "observed_enabled": {"one@test", "two@test"},
            "extensions": [self.ext],
        }
        params.update(overrides)
        return self.store.create_snapshot(**params)

    def test_snapshot_round_trip_manifest_and_checksums(self) -> None:
        snapshot = self.create()
        self.assertRegex(snapshot.id, r"^20261230T12\d{4}\d{6}Z-[0-9a-f]{8}$")
        self.assertEqual(snapshot.kind, "guard")
        self.assertEqual(snapshot.running_version, "51.2")
        self.assertEqual(snapshot.target_family, "52")
        self.assertEqual(snapshot.dump, "[/]\nclock-format='24h'\n")
        self.assertTrue(snapshot.enabled_key.is_set)
        self.assertEqual(snapshot.enabled_key.values, ("one@test", "two@test"))
        self.assertFalse(snapshot.disabled_key.is_set)
        self.assertIsNone(snapshot.disabled_key.values)
        self.assertIn("guarded@test", snapshot.ledger)
        self.assertEqual(count_dconf_keys(snapshot.dump), 1)

        directory = self.store.snapshots_dir / snapshot.id
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "extensions.dconf").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((directory / "manifest.json").stat().st_mode), 0o600)
        self.assertFalse((directory / "disabled-extensions.txt").exists())
        manifest = json.loads((directory / "manifest.json").read_text())
        self.assertEqual(manifest["observed_enabled"], ["one@test", "two@test"])
        self.assertEqual(manifest["extensions"][0]["uuid"], "one@test")
        self.assertEqual(manifest["tool_version"], "1.0.0")
        self.assertEqual(set(manifest["files"]), {"extensions.dconf", "enabled-extensions.txt"})
        self.assertEqual(self.store.list_snapshot_ids(), [snapshot.id])
        self.assertEqual(self.store.load_latest_snapshot().id, snapshot.id)
        self.assertEqual(stat.S_IMODE(self.store.root.stat().st_mode), 0o700)

    def test_explicit_empty_disabled_list_is_preserved(self) -> None:
        self.sandbox.fake.dconf.disabled_raw = "@as []"
        snapshot = self.create()
        self.assertTrue(snapshot.disabled_key.is_set)
        self.assertEqual(snapshot.disabled_key.values, ())
        self.assertIn("disabled-extensions.txt", snapshot.manifest["files"])

    def test_multiple_snapshots_are_sorted_and_latest_wins(self) -> None:
        first = self.create()
        second = self.create(kind="pre-restore")
        self.assertLess(first.id, second.id)
        self.assertEqual(self.store.list_snapshot_ids(), [first.id, second.id])
        self.assertEqual(self.store.latest_snapshot_id(), second.id)

    def test_invalid_dconf_list_aborts_without_leaving_a_snapshot(self) -> None:
        self.sandbox.fake.dconf.enabled_raw = "not-an-array"
        with self.assertRaises(StateError) as context:
            self.create()
        self.assertIn("enabled-extensions", str(context.exception))
        self.assertEqual(self.store.list_snapshot_ids(), [])
        leftovers = [p for p in self.store.snapshots_dir.iterdir() if p.name.startswith(".tmp-")]
        self.assertEqual(leftovers, [])

    def test_dconf_dump_failure_aborts(self) -> None:
        def handler(argv, _input):
            if argv[:2] == ("dconf", "dump"):
                return completed(1, stderr="D-Bus unavailable")
            return self.sandbox.fake.handle(argv, _input)

        tools = SystemTools(ScriptedRunner(handler), which=self.sandbox.which)
        with self.assertRaises(StateError) as context:
            self.create(tools=tools)
        self.assertIn("D-Bus unavailable", str(context.exception))
        self.assertEqual(self.store.list_snapshot_ids(), [])

    def test_checksum_detects_tampering(self) -> None:
        snapshot = self.create()
        dump_path = self.store.snapshots_dir / snapshot.id / "extensions.dconf"
        dump_path.write_text("[/]\nclock-format='12h'\n")
        with self.assertRaises(StateError) as context:
            self.store.load_snapshot(snapshot.id)
        self.assertIn("checksum mismatch", str(context.exception))

    def test_manifest_file_list_tampering_is_rejected(self) -> None:
        snapshot = self.create()
        directory = self.store.snapshots_dir / snapshot.id
        manifest = json.loads((directory / "manifest.json").read_text())
        manifest["files"]["/etc/passwd"] = "0" * 64
        (directory / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaises(StateError):
            self.store.load_snapshot(snapshot.id)

    def test_invalid_snapshot_ids_and_missing_snapshot(self) -> None:
        for value in ("../escape", "latest", "20261230T120000000000Z-XYZ", "", "."):
            with self.subTest(value=value), self.assertRaises(StateError):
                self.store.load_snapshot(value)
        with self.assertRaises(StateError):
            self.store.load_snapshot("20261230T120000000000Z-abcdef")
        with self.assertRaises(StateError):
            self.store.load_latest_snapshot()

    def test_snapshot_cannot_be_loaded_through_symlink(self) -> None:
        snapshot = self.create()
        link = self.store.snapshots_dir / "20261230T120000000000Z-abcdef"
        link.symlink_to(self.store.snapshots_dir / snapshot.id, target_is_directory=True)
        with self.assertRaises(StateError):
            self.store.load_snapshot(link.name)

    def test_symlinked_manifest_and_snapshots_directory_are_rejected(self) -> None:
        snapshot = self.create()
        directory = self.store.snapshots_dir / snapshot.id
        manifest = directory / "manifest.json"
        external = directory.parent / "external-manifest.json"
        external.write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
        manifest.unlink()
        manifest.symlink_to(external)
        with self.assertRaises(StateError) as context:
            self.store.load_snapshot(snapshot.id)
        self.assertIn("regular manifest.json", str(context.exception))

        linked_store = StateStore(Path(self.temp.name) / "other-state")
        linked_store._ensure_root()
        linked_store.snapshots_dir.symlink_to(self.store.snapshots_dir, target_is_directory=True)
        with self.assertRaises(StateError):
            linked_store.load_snapshot(snapshot.id)

    def test_isoformat_z_normalizes_naive_and_offset_times(self) -> None:
        self.assertEqual(isoformat_z(datetime(2026, 1, 2, 3, 4, 5)), "2026-01-02T03:04:05Z")
        aware = datetime(2026, 1, 2, 4, 4, 5, tzinfo=timezone(timedelta(hours=2)))
        self.assertEqual(isoformat_z(aware), "2026-01-02T02:04:05Z")


if __name__ == "__main__":
    unittest.main()
