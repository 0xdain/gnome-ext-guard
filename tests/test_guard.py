from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.commands.guard import GuardOptions, run_guard
from gnome_ext_guard.errors import PreflightError, StateError
from tests.helpers import Sandbox


class GuardCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()
        self.sandbox.fake.dconf.enabled_raw = "['bad@test', 'good@test', 'system@test']"
        self.sandbox.fake.dconf.disabled_raw = None

    def tearDown(self) -> None:
        self.temp.cleanup()

    def add(
        self,
        uuid: str,
        *,
        versions: tuple[str, ...] = ("51",),
        enabled: bool = True,
        scope: str = "user",
        name: str | None = None,
    ) -> None:
        self.sandbox.add_extension(
            uuid, shell_versions=versions, name=name or uuid, version="7", scope=scope
        )
        if enabled:
            self.sandbox.fake.enabled.add(uuid)

    def test_dry_run_classifies_without_writing_or_calling_mutators(self) -> None:
        self.add("bad@test", versions=("51",), name="Bad")
        self.add("good@test", versions=("51", "52"), name="Good")
        self.add("system@test", versions=("51",), scope="system", name="System")
        self.add("off@test", versions=("51",), enabled=False, name="Off")
        self.add("unknown@test", versions=(), name="Unknown")
        code = run_guard(self.runtime, GuardOptions(target="52", dry_run=True))
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Dry run: no files or extensions were changed.", output)
        self.assertIn("Would disable 1 enabled incompatible user extension for target 52.", output)
        self.assertIn("Bad (bad@test)", output)
        self.assertEqual(
            self.sandbox.fake.enabled, {"bad@test", "good@test", "system@test", "unknown@test"}
        )
        self.assertFalse((self.sandbox.state_home / "gnome-ext-guard").exists())
        commands = self.sandbox.runner.commands()
        self.assertNotIn(("gnome-extensions", "disable", "bad@test"), commands)
        self.assertNotIn(("gnome-extensions", "enable", "bad@test"), commands)
        self.assertFalse(any(command[:2] == ("dconf", "write") for command in commands))
        self.assertIn("unknown@test", self.sandbox.stderr.getvalue())

    def test_real_guard_uses_pending_pacman_target_snapshots_then_disables(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        self.add("bad@test", versions=("51",), name="Bad")
        self.add("good@test", versions=("51", "52"), name="Good")
        self.add("system@test", versions=("51",), scope="system", name="System")
        self.add("off@test", versions=("51",), enabled=False, name="Off")
        code = run_guard(self.runtime, GuardOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.enabled, {"good@test", "system@test"})
        ledger = self.runtime.store.load_ledger()
        self.assertEqual(set(ledger), {"bad@test"})
        entry = ledger["bad@test"]
        self.assertEqual(entry["state"], "disabled")
        self.assertEqual(entry["target"], "52")
        self.assertEqual(entry["origin"], "guard")
        self.assertEqual(entry["extension_version"], "7")
        snapshot = self.runtime.store.load_latest_snapshot()
        self.assertEqual(entry["snapshot_id"], snapshot.id)
        self.assertEqual(snapshot.kind, "guard")
        self.assertEqual(snapshot.target_family, "52")
        self.assertEqual(snapshot.ledger, {})
        self.assertEqual(snapshot.enabled_key.values, ("bad@test", "good@test", "system@test"))
        self.assertEqual(
            snapshot.manifest["observed_enabled"], ["bad@test", "good@test", "system@test"]
        )

        commands = self.sandbox.runner.commands()
        disable_index = commands.index(("gnome-extensions", "disable", "bad@test"))
        dump_index = commands.index(("dconf", "dump", "/org/gnome/shell/extensions/"))
        self.assertLess(dump_index, disable_index)
        self.assertNotIn(("gnome-extensions", "disable", "good@test"), commands)
        self.assertNotIn(("gnome-extensions", "disable", "system@test"), commands)
        self.assertNotIn(("gnome-extensions", "disable", "off@test"), commands)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Guard target: 52 (source: pacman -Qu)", output)
        self.assertIn(f"Snapshot saved: {snapshot.id} (1 dconf key", output)
        self.assertIn("Disabled 1 extension.", output)
        self.assertIn("Bad (bad@test)", output)
        # Guard decisions use installed metadata only; a broken API cannot block safety.
        self.assertEqual(self.sandbox.ego.urls, [])

    def test_explicit_target_works_without_pending_update_and_still_snapshots(self) -> None:
        self.add("ok@test", versions=("51", "52"))
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 0)
        snapshot = self.runtime.store.load_latest_snapshot()
        self.assertEqual(snapshot.kind, "guard")
        self.assertEqual(snapshot.target_family, "52")
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertIn("Snapshot saved:", self.sandbox.stdout.getvalue())
        self.assertIn("Disabled 0 extensions.", self.sandbox.stdout.getvalue())

    def test_guard_requires_a_target_or_pending_update(self) -> None:
        self.add("bad@test", versions=("51",))
        with self.assertRaises(PreflightError) as context:
            run_guard(self.runtime, GuardOptions())
        self.assertIn("--target", str(context.exception))
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [])
        self.assertEqual(self.sandbox.fake.enabled, {"bad@test"})

    def test_pending_update_with_unparseable_family_requires_explicit_target(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:future-1\n"
        self.add("bad@test", versions=("51",))
        with self.assertRaises(PreflightError):
            run_guard(self.runtime, GuardOptions())
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [])

    def test_missing_live_state_aborts_before_snapshot(self) -> None:
        self.add("bad@test", versions=("51",))
        self.sandbox.fake.live_available = False
        with self.assertRaises(PreflightError):
            run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [])
        self.assertEqual(self.runtime.store.load_ledger(), {})

    def test_snapshot_failure_prevents_any_disable(self) -> None:
        self.sandbox.fake.dconf.enabled_raw = "broken-gvariant"
        self.add("bad@test", versions=("51",))
        with self.assertRaises(StateError):
            run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(self.sandbox.fake.enabled, {"bad@test"})
        self.runtime.store._ensure_root()
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [])
        self.assertNotIn(
            ("gnome-extensions", "disable", "bad@test"), self.sandbox.runner.commands()
        )

    def test_disable_failure_removes_intent_and_keeps_extension_enabled(self) -> None:
        self.add("bad@test", versions=("51",))
        self.sandbox.fake.disable_behavior["bad@test"] = "fail"
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 1)
        self.assertEqual(self.sandbox.fake.enabled, {"bad@test"})
        self.assertEqual(self.runtime.store.load_ledger(), {})
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Failed to disable 1 extension", output)
        self.assertIn("extension refused disable", output)
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 1)

    def test_disable_that_leaves_extension_enabled_is_a_failure(self) -> None:
        self.add("bad@test", versions=("51",))
        self.sandbox.fake.disable_behavior["bad@test"] = "noop"
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 1)
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertIn("extension is still enabled", self.sandbox.stdout.getvalue())

    def test_successful_disable_with_unverifiable_live_state_keeps_pending_intent(self) -> None:
        self.add("bad@test", versions=("51",))
        self.sandbox.fake.disable_behavior["bad@test"] = "unavailable"
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 1)
        ledger = self.runtime.store.load_ledger()
        self.assertEqual(ledger["bad@test"]["state"], "disabling")
        self.assertIn("could not be verified", self.sandbox.stdout.getvalue())
        self.assertEqual(len(self.runtime.store.list_snapshot_ids()), 1)

    def test_one_failure_does_not_prevent_other_candidates(self) -> None:
        self.add("bad1@test", versions=("51",))
        self.add("bad2@test", versions=("51",))
        self.sandbox.fake.enable_behavior["bad1@test"] = "ok"
        self.sandbox.fake.disable_behavior["bad1@test"] = "fail"
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 1)
        self.assertEqual(self.runtime.store.load_ledger().keys(), {"bad2@test"})
        self.assertEqual(self.sandbox.fake.enabled, {"bad1@test"})

    def test_already_guarded_ledger_entry_is_preserved_and_not_reintroduced(self) -> None:
        self.add("other@test", versions=("51",))
        existing = {
            "bad@test": {
                "uuid": "bad@test",
                "name": "Bad",
                "state": "disabling",
                "snapshot_id": "20261230T120000000000Z-aaaaaa",
                "target": "52",
                "since": "2026-12-30T12:00:00Z",
                "extension_version": "1",
                "origin": "guard",
            }
        }
        self.sandbox.store.save_ledger(existing)
        # Simulate a crash before disable: the extension is actually still enabled.
        self.add("bad@test", versions=("51",))
        code = run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(code, 0)
        ledger = self.runtime.store.load_ledger()
        self.assertEqual(ledger["bad@test"], existing["bad@test"])
        self.assertNotIn(
            ("gnome-extensions", "disable", "bad@test"), self.sandbox.runner.commands()
        )
        self.assertEqual(self.runtime.store.load_latest_snapshot().ledger, existing)

    def test_lock_contention_aborts_before_changes(self) -> None:
        self.add("bad@test", versions=("51",))
        with self.runtime.store.lock(), self.assertRaises(StateError):
            run_guard(self.runtime, GuardOptions(target="52"))
        self.assertEqual(self.sandbox.fake.enabled, {"bad@test"})
        self.assertEqual(self.runtime.store.list_snapshot_ids(), [])


if __name__ == "__main__":
    unittest.main()
