from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.commands.guard import GuardOptions, run_guard
from gnome_ext_guard.commands.restore import RestoreOptions, run_restore
from gnome_ext_guard.commands.sync import SyncOptions, run_sync
from gnome_ext_guard.errors import RestoreError, StateError
from gnome_ext_guard.system import ENABLED_KEY
from tests.helpers import Sandbox


class RestoreCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='24h'\n"
        self.sandbox.fake.dconf.enabled_raw = "['bad@test', 'keep@test', 'off@test']"
        self.sandbox.fake.dconf.disabled_raw = "['user-off@test']"
        self.sandbox.add_extension("bad@test", shell_versions=("51",), name="Bad")
        self.sandbox.add_extension("keep@test", shell_versions=("51", "52"), name="Keep")
        self.sandbox.add_extension("off@test", shell_versions=("51", "52"), name="Off")
        self.sandbox.add_extension("user-off@test", shell_versions=("51", "52"), name="User Off")
        self.sandbox.set_enabled("bad@test", "keep@test")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_guard_snapshot(self):
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 0)
        self.sandbox.reset_io()
        return self.runtime.store.load_latest_snapshot()

    def test_guard_then_restore_round_trip_with_automatic_backup(self) -> None:
        guard_snapshot = self.make_guard_snapshot()
        self.assertIn("bad@test", self.runtime.store.load_ledger())
        # Simulate edits made after the guard snapshot.
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='12h'\nnew-key=true\n"
        self.sandbox.fake.dconf.enabled_raw = "['bad@test', 'keep@test', 'late@test']"
        self.sandbox.fake.dconf.disabled_raw = None

        code = run_restore(self.runtime, RestoreOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.dconf.dump_text, "[/]\nclock-format='24h'\n")
        self.assertEqual(
            self.sandbox.fake.dconf.enabled_raw,
            "['bad@test', 'keep@test', 'off@test']",
        )
        self.assertEqual(self.sandbox.fake.dconf.disabled_raw, "['user-off@test']")
        self.assertEqual(self.runtime.store.load_ledger(), {})

        snapshots = self.runtime.store.list_snapshot_ids()
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[0], guard_snapshot.id)
        automatic = self.runtime.store.load_snapshot(snapshots[1])
        self.assertEqual(automatic.kind, "pre-restore")
        self.assertEqual(set(automatic.ledger), {"bad@test"})
        self.assertEqual(automatic.enabled_key.values, ("bad@test", "keep@test", "late@test"))
        self.assertIn("clock-format='12h'", automatic.dump)

        output = self.sandbox.stdout.getvalue()
        self.assertIn(f"Pre-restore snapshot saved: {automatic.id}", output)
        self.assertIn(f"Snapshot: {guard_snapshot.id} (guard", output)
        self.assertIn("Restored 1 dconf key", output)
        self.assertIn("enabled-extensions: 3 entries", output)
        self.assertIn("disabled-extensions: 1 entry", output)
        self.assertIn("No restored user extension was withheld as incompatible.", output)
        self.assertIn("Guard ledger after restore: 0 guarded extensions", output)

    def test_restore_withholds_incompatible_user_extension_then_sync_enables_it(self) -> None:
        snapshot = self.make_guard_snapshot()
        self.sandbox.fake.shell_version = "52.1"
        self.sandbox.set_enabled()  # The new Shell disabled the old extension.

        code = run_restore(self.runtime, RestoreOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.dconf.enabled_raw, "['keep@test', 'off@test']")
        self.assertEqual(self.sandbox.fake.dconf.disabled_raw, "['user-off@test', 'bad@test']")
        ledger = self.runtime.store.load_ledger()
        self.assertEqual(set(ledger), {"bad@test"})
        self.assertEqual(ledger["bad@test"]["origin"], "restore")
        self.assertEqual(ledger["bad@test"]["snapshot_id"], snapshot.id)
        self.assertEqual(ledger["bad@test"]["target"], "52")
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Withheld 1 incompatible user extension for GNOME Shell 52:", output)
        self.assertIn("Bad (bad@test)", output)
        self.assertIn("Added for later sync: bad@test", output)

        # The user now updates the extension for GNOME 52 and runs sync.
        self.sandbox.add_extension("bad@test", shell_versions=("51", "52"), name="Bad", version="2")
        self.sandbox.reset_io()
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.enabled, {"bad@test"})
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertIn("Re-enabled 1 extension", self.sandbox.stdout.getvalue())

    def test_updated_extension_is_not_withheld(self) -> None:
        self.make_guard_snapshot()
        self.sandbox.fake.shell_version = "52.1"
        self.sandbox.add_extension("bad@test", shell_versions=("51", "52"), name="Bad", version="2")
        self.sandbox.set_enabled()
        code = run_restore(self.runtime, RestoreOptions())
        self.assertEqual(code, 0)
        self.assertEqual(
            self.sandbox.fake.dconf.enabled_raw, "['bad@test', 'keep@test', 'off@test']"
        )
        self.assertEqual(self.sandbox.fake.dconf.disabled_raw, "['user-off@test']")
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertIn("No restored user extension was withheld", self.sandbox.stdout.getvalue())

    def test_unset_and_explicit_empty_keys_are_restored_distinctly(self) -> None:
        self.sandbox.fake.dconf.dump_text = ""
        self.sandbox.fake.dconf.enabled_raw = None
        self.sandbox.fake.dconf.disabled_raw = "@as []"
        snapshot = self.runtime.store.create_snapshot(
            kind="guard",
            running=self.runtime.tools.running_shell(),
            target_family="52",
            tools=self.runtime.tools,
            ledger={},
        )
        self.sandbox.fake.dconf.dump_text = "[/]\nother='value'\n"
        self.sandbox.fake.dconf.enabled_raw = "['bad@test']"
        self.sandbox.fake.dconf.disabled_raw = "['keep@test']"
        self.sandbox.reset_io()

        code = run_restore(self.runtime, RestoreOptions(snapshot=snapshot.id))
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.dconf.dump_text, "")
        self.assertIsNone(self.sandbox.fake.dconf.enabled_raw)
        self.assertEqual(self.sandbox.fake.dconf.disabled_raw, "@as []")
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Restored 0 dconf keys", output)
        self.assertIn("enabled-extensions: unset", output)
        self.assertIn("disabled-extensions: 0 entries", output)

    def test_explicit_snapshot_selection_uses_older_dump(self) -> None:
        first = self.runtime.store.create_snapshot(
            kind="guard",
            running=self.runtime.tools.running_shell(),
            target_family="52",
            tools=self.runtime.tools,
            ledger={},
        )
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='12h'\n"
        second = self.runtime.store.create_snapshot(
            kind="guard",
            running=self.runtime.tools.running_shell(),
            target_family="52",
            tools=self.runtime.tools,
            ledger={},
        )
        self.assertLess(first.id, second.id)
        self.sandbox.reset_io()
        code = run_restore(self.runtime, RestoreOptions(snapshot=first.id))
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.dconf.dump_text, "[/]\nclock-format='24h'\n")
        self.assertIn(f"Snapshot: {first.id}", self.sandbox.stdout.getvalue())
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 3)

    def test_ledger_reconciliation_releases_enabled_entries_and_keeps_disabled_entries(
        self,
    ) -> None:
        def entry(uuid: str) -> dict[str, object]:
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

        self.sandbox.fake.dconf.enabled_raw = "['keep@test']"
        self.sandbox.fake.dconf.disabled_raw = "['off@test']"
        snapshot = self.runtime.store.create_snapshot(
            kind="guard",
            running=self.runtime.tools.running_shell(),
            target_family="52",
            tools=self.runtime.tools,
            ledger={"keep@test": entry("keep@test"), "off@test": entry("off@test")},
        )
        self.sandbox.reset_io()
        code = run_restore(self.runtime, RestoreOptions(snapshot=snapshot.id))
        self.assertEqual(code, 0)
        self.assertEqual(set(self.runtime.store.load_ledger()), {"off@test"})
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Released because restore enables them: keep@test", output)

    def test_dry_run_writes_nothing_and_saves_no_snapshot(self) -> None:
        snapshot = self.make_guard_snapshot()
        self.sandbox.fake.shell_version = "52.1"
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='12h'\n"
        self.sandbox.fake.dconf.enabled_raw = "['late@test']"
        self.sandbox.fake.dconf.disabled_raw = None
        ledger_before = self.runtime.store.ledger_path.read_bytes()
        before_ids = self.runtime.store.list_snapshot_ids()

        code = run_restore(self.runtime, RestoreOptions(dry_run=True))
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.dconf.dump_text, "[/]\nclock-format='12h'\n")
        self.assertEqual(self.sandbox.fake.dconf.enabled_raw, "['late@test']")
        self.assertIsNone(self.sandbox.fake.dconf.disabled_raw)
        self.assertEqual(self.runtime.store.ledger_path.read_bytes(), ledger_before)
        self.assertEqual(self.runtime.store.list_snapshot_ids(), before_ids)
        self.assertNotIn(
            ("dconf", "reset", "-f", "/org/gnome/shell/extensions/"), self.sandbox.runner.commands()
        )
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Dry run: no files or extensions were changed.", output)
        self.assertIn(f"Snapshot: {snapshot.id}", output)
        self.assertIn("Withholding 1 incompatible user extension for GNOME Shell 52:", output)
        self.assertIn("No pre-restore snapshot was written in dry-run mode.", output)

    def test_failed_load_rolls_back_state_and_ledger_from_automatic_snapshot(self) -> None:
        self.make_guard_snapshot()
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='12h'\npost-guard=true\n"
        self.sandbox.fake.dconf.enabled_raw = "['bad@test', 'keep@test', 'late@test']"
        self.sandbox.fake.dconf.disabled_raw = None
        ledger_before = self.runtime.store.load_ledger()
        self.sandbox.fake.dconf.fail_load_times = 1
        self.sandbox.reset_io()

        with self.assertRaises(RestoreError) as context:
            run_restore(self.runtime, RestoreOptions())
        message = str(context.exception)
        self.assertIn("restore failed:", message)
        self.assertIn("Pre-restore snapshot:", message)
        self.assertIn("Previous state was restored.", message)
        self.assertEqual(
            self.sandbox.fake.dconf.dump_text, "[/]\nclock-format='12h'\npost-guard=true\n"
        )
        self.assertEqual(
            self.sandbox.fake.dconf.enabled_raw, "['bad@test', 'keep@test', 'late@test']"
        )
        self.assertIsNone(self.sandbox.fake.dconf.disabled_raw)
        self.assertEqual(self.runtime.store.load_ledger(), ledger_before)
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 2)
        self.assertEqual(self.sandbox.stdout.getvalue(), "")

    def test_key_write_failure_after_settings_load_rolls_back_everything(self) -> None:
        self.make_guard_snapshot()
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='12h'\n"
        self.sandbox.fake.dconf.enabled_raw = "['late@test']"
        self.sandbox.fake.dconf.disabled_raw = "['also-late@test']"
        self.sandbox.fake.dconf.fail_write_keys_once.add(ENABLED_KEY)
        ledger_before = self.runtime.store.load_ledger()
        self.sandbox.reset_io()

        with self.assertRaises(RestoreError) as context:
            run_restore(self.runtime, RestoreOptions())
        self.assertIn("Previous state was restored.", str(context.exception))
        self.assertEqual(self.sandbox.fake.dconf.dump_text, "[/]\nclock-format='12h'\n")
        self.assertEqual(self.sandbox.fake.dconf.enabled_raw, "['late@test']")
        self.assertEqual(self.sandbox.fake.dconf.disabled_raw, "['also-late@test']")
        self.assertEqual(self.runtime.store.load_ledger(), ledger_before)

    def test_rollback_failure_is_reported_with_automatic_snapshot_id(self) -> None:
        self.make_guard_snapshot()
        self.sandbox.fake.dconf.fail_load_always = True
        with self.assertRaises(RestoreError) as context:
            run_restore(self.runtime, RestoreOptions())
        message = str(context.exception)
        self.assertIn("Rollback also failed:", message)
        self.assertIn("load failed", message)
        self.assertRegex(message, r"Pre-restore snapshot: 2026\d{4}T\d{12}Z-[0-9a-f]{8}")
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 2)

    def test_corrupt_snapshot_is_rejected_before_automatic_backup(self) -> None:
        snapshot = self.make_guard_snapshot()
        dump_path = self.runtime.store.snapshots_dir / snapshot.id / "extensions.dconf"
        dump_path.write_text("[/]\ntampered=true\n")
        before_dump = self.sandbox.fake.dconf.dump_text
        with self.assertRaises(StateError) as context:
            run_restore(self.runtime, RestoreOptions())
        self.assertIn("checksum mismatch", str(context.exception))
        self.assertEqual(self.sandbox.fake.dconf.dump_text, before_dump)
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [snapshot.id])

    def test_missing_or_invalid_snapshot_is_rejected_without_changes(self) -> None:
        with self.assertRaises(StateError):
            run_restore(self.runtime, RestoreOptions())
        snapshot = self.make_guard_snapshot()
        with self.assertRaises(StateError):
            run_restore(self.runtime, RestoreOptions(snapshot="../escape"))
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [snapshot.id])

    def test_lock_contention_aborts_before_backup(self) -> None:
        self.make_guard_snapshot()
        with self.runtime.store.lock(), self.assertRaises(StateError):
            run_restore(self.runtime, RestoreOptions())
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 1)


if __name__ == "__main__":
    unittest.main()
