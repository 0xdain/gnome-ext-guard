from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.commands.sync import SyncOptions, run_sync
from gnome_ext_guard.ego import HttpResponse
from tests.helpers import Sandbox, ego_payload


def guard_entry(
    uuid: str, *, name: str | None = None, state: str = "disabled"
) -> dict[str, object]:
    return {
        "uuid": uuid,
        "name": name or uuid,
        "state": state,
        "snapshot_id": "20261230T120000000000Z-aaaaaa",
        "target": "52",
        "since": "2026-12-30T12:00:00Z",
        "extension_version": "1",
        "origin": "guard",
    }


class SyncCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def ledger(self, *uuids: str, state: str = "disabled") -> None:
        self.sandbox.store.save_ledger({uuid: guard_entry(uuid, state=state) for uuid in uuids})

    def add(self, uuid: str, versions: tuple[str, ...] = ("51",), name: str | None = None) -> None:
        self.sandbox.add_extension(uuid, shell_versions=versions, name=name or uuid, version="2")

    def test_no_ledger_is_a_noop_and_needs_no_session(self) -> None:
        self.sandbox.fake.live_available = False
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.stdout.getvalue(), "No guarded extensions to sync.\n")
        self.assertFalse(
            any(call.argv[0] == "gnome-extensions" for call in self.sandbox.runner.calls)
        )

    def test_dry_run_previews_enable_release_and_update_guidance(self) -> None:
        self.add("ready@test", ("51",), "Ready")
        self.add("incompatible@test", ("50",), "Incompatible")
        self.add("unknown@test", (), "Unknown")
        self.add("already@test", ("51",), "Already")
        self.add("missing-placeholder@test", ("51",))
        self.ledger("ready@test", "incompatible@test", "unknown@test", "already@test")
        ledger = self.sandbox.store.load_ledger()
        ledger["missing@test"] = guard_entry("missing@test", name="Missing")
        self.sandbox.store.save_ledger(ledger)
        self.sandbox.set_enabled("already@test")
        self.sandbox.ego.set_json(
            "incompatible@test", ego_payload("incompatible@test", versions={"51": 12})
        )
        before = self.sandbox.store.ledger_path.read_bytes()
        code = run_sync(self.runtime, SyncOptions(dry_run=True))
        self.assertEqual(code, 0)
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Dry run: no files or extensions were changed.", output)
        self.assertIn("Would re-enable 1 guarded extension:", output)
        self.assertIn("Ready (ready@test)", output)
        self.assertIn("Would release 2 ledger entries:", output)
        self.assertIn("Missing (missing@test)", output)
        self.assertIn("Already (already@test): already enabled", output)
        self.assertIn("Still guarded: 2 extensions", output)
        self.assertIn("update available: release v12 supports GNOME Shell 51", output)
        self.assertIn("Unknown (unknown@test)", output)
        self.assertEqual(self.sandbox.store.ledger_path.read_bytes(), before)
        self.assertEqual(self.sandbox.fake.enabled, {"already@test"})
        self.assertNotIn(
            ("gnome-extensions", "enable", "ready@test"), self.sandbox.runner.commands()
        )
        self.assertEqual(self.sandbox.ego.urls[0].count("incompatible%40test"), 1)

    def test_real_sync_enables_ready_extension_and_keeps_incompatible(self) -> None:
        self.add("ready@test", ("51",), "Ready")
        self.add("waiting@test", ("50",), "Waiting")
        self.ledger("ready@test", "waiting@test", state="disabling")
        self.sandbox.ego.set_response("waiting@test", HttpResponse(404, b"gone"))
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.fake.enabled, {"ready@test"})
        remaining = self.sandbox.store.load_ledger()
        self.assertEqual(set(remaining), {"waiting@test"})
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Re-enabled 1 extension:", output)
        self.assertIn("Ready (ready@test)", output)
        self.assertIn("Still guarded: 1 extension", output)
        self.assertIn("not listed on extensions.gnome.org", output)
        commands = self.sandbox.runner.commands()
        self.assertIn(("gnome-extensions", "enable", "ready@test"), commands)
        self.assertNotIn(("gnome-extensions", "disable", "ready@test"), commands)
        # Ready extensions are gated by local metadata; only staying entries query EGO.
        self.assertEqual(len(self.sandbox.ego.urls), 1)
        self.assertIn("waiting%40test", self.sandbox.ego.urls[0])

    def test_release_missing_and_already_enabled_entries(self) -> None:
        self.add("already@test", ("50",), "Already")
        self.sandbox.set_enabled("already@test")
        self.ledger("already@test", "missing@test")
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 0)
        self.assertEqual(self.sandbox.store.load_ledger(), {})
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Released 2 ledger entries:", output)
        self.assertIn("Already (already@test): already enabled", output)
        self.assertIn("missing@test", output)

    def test_remaining_reasons_for_incompatible_unlisted_and_api_error(self) -> None:
        self.add("nogo@test", ("50",))
        self.add("update@test", ("50",))
        self.add("unlisted@test", ("50",))
        self.add("offline@test", ("50",))
        self.add("unknown@test", ())
        self.ledger("nogo@test", "update@test", "unlisted@test", "offline@test", "unknown@test")
        self.sandbox.ego.set_json("nogo@test", ego_payload("nogo@test", versions={"50": 1}))
        self.sandbox.ego.set_json("update@test", ego_payload("update@test", versions={"51": 2}))
        # ScriptedEgo has no response for unlisted -> 404.
        self.sandbox.ego.set_response("offline@test", [HttpResponse(503, b"down")] * 4)
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 0)
        self.assertEqual(
            set(self.sandbox.store.load_ledger()),
            {"nogo@test", "update@test", "unlisted@test", "offline@test", "unknown@test"},
        )
        output = self.sandbox.stdout.getvalue()
        self.assertIn("update available: release v2 supports GNOME Shell 51", output)
        self.assertIn("extensions.gnome.org has no compatible release yet", output)
        self.assertIn("not listed on extensions.gnome.org", output)
        self.assertIn("online update status is unavailable", output)
        self.assertIn(
            "installed metadata is unreadable or declares no usable shell versions", output
        )
        queried = [url for url in self.sandbox.ego.urls]
        self.assertFalse(any("unknown%40test" in url for url in queried))

    def test_enable_command_failure_keeps_ledger_without_rollback(self) -> None:
        self.add("ready@test", ("51",), "Ready")
        self.ledger("ready@test")
        self.sandbox.fake.enable_behavior["ready@test"] = "fail"
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 1)
        self.assertEqual(set(self.sandbox.store.load_ledger()), {"ready@test"})
        self.assertEqual(self.sandbox.fake.enabled, set())
        output = self.sandbox.stdout.getvalue()
        self.assertIn("Failed to re-enable 1 extension", output)
        self.assertIn("extension refused enable", output)
        commands = self.sandbox.runner.commands()
        self.assertIn(("gnome-extensions", "enable", "ready@test"), commands)
        self.assertNotIn(("gnome-extensions", "disable", "ready@test"), commands)

    def test_successful_enable_that_is_not_visible_is_rolled_back(self) -> None:
        self.add("ready@test", ("51",), "Ready")
        self.ledger("ready@test")
        self.sandbox.fake.enable_behavior["ready@test"] = "noop"
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 1)
        self.assertEqual(set(self.sandbox.store.load_ledger()), {"ready@test"})
        self.assertEqual(self.sandbox.fake.enabled, set())
        output = self.sandbox.stdout.getvalue()
        self.assertIn("extension was not reported as enabled after enabling", output)
        self.assertIn("rolled back to disabled", output)
        commands = self.sandbox.runner.commands()
        self.assertIn(("gnome-extensions", "disable", "ready@test"), commands)

    def test_unverifiable_enable_attempt_is_rolled_back_and_kept_guarded(self) -> None:
        self.add("ready@test", ("51",), "Ready")
        self.ledger("ready@test")
        self.sandbox.fake.enable_behavior["ready@test"] = "unavailable"
        code = run_sync(self.runtime, SyncOptions())
        self.assertEqual(code, 1)
        self.assertEqual(set(self.sandbox.store.load_ledger()), {"ready@test"})
        self.assertEqual(self.sandbox.fake.enabled, set())
        output = self.sandbox.stdout.getvalue()
        self.assertIn("could not verify extension state", output)
        self.assertIn("rolled back to disabled", output)

    def test_missing_live_state_aborts_real_and_dry_run_without_changes(self) -> None:
        from gnome_ext_guard.errors import PreflightError

        self.add("ready@test", ("51",))
        self.ledger("ready@test")
        self.sandbox.fake.live_available = False
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaises(PreflightError):
                run_sync(self.runtime, SyncOptions(dry_run=dry_run))
        self.assertEqual(set(self.sandbox.store.load_ledger()), {"ready@test"})
        self.assertEqual(self.sandbox.fake.enabled, set())

    def test_lock_contention_aborts(self) -> None:
        from gnome_ext_guard.errors import StateError

        self.add("ready@test", ("51",))
        self.ledger("ready@test")
        with self.runtime.store.lock(), self.assertRaises(StateError):
            run_sync(self.runtime, SyncOptions())
        self.assertEqual(set(self.runtime.store.load_ledger()), {"ready@test"})
        self.assertEqual(self.sandbox.fake.enabled, set())

    def test_corrupt_ledger_is_a_state_error(self) -> None:
        from gnome_ext_guard.errors import StateError

        self.runtime.store._ensure_root()
        self.runtime.store.ledger_path.write_text("not json")
        with self.assertRaises(StateError):
            run_sync(self.runtime, SyncOptions())


if __name__ == "__main__":
    unittest.main()
