from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.cli import main
from tests.helpers import Sandbox, ego_payload


class UpgradeLifecycleTests(unittest.TestCase):
    """End-to-end simulation of a GNOME 51 -> 52 upgrade across all commands."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()
        self.uuid = "dash@test"
        self.sandbox.add_extension("dash@test", shell_versions=("51",), name="Dash", version="10")
        self.sandbox.add_extension(
            "stable@test", shell_versions=("51", "52"), name="Stable", version="20"
        )
        self.sandbox.add_extension(
            "vendor@test", shell_versions=("51",), name="Vendor", version="30", scope="system"
        )
        self.sandbox.fake.enabled = {"dash@test", "stable@test", "vendor@test"}
        self.sandbox.fake.dconf.dump_text = "[/]\nclock-format='24h'\n"
        self.sandbox.fake.dconf.enabled_raw = "['dash@test', 'stable@test', 'vendor@test']"
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        self.sandbox.ego.set_json(
            "dash@test", ego_payload("dash@test", versions={"45": 8, "51": 10}, name="Dash")
        )
        self.sandbox.ego.set_json(
            "stable@test", ego_payload("stable@test", versions={"51": 20, "52": 21}, name="Stable")
        )
        self.sandbox.ego.set_json(
            "vendor@test", ego_payload("vendor@test", versions={"51": 30}, name="Vendor")
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_cli(self, *args: str) -> int:
        self.sandbox.reset_io()
        return main(list(args), runtime=self.runtime)

    def check_json(self, *args: str) -> tuple[int, dict]:
        code = self.run_cli("check", "--json", *args)
        return code, json.loads(self.sandbox.stdout.getvalue())

    def test_full_upgrade_and_recovery_flow(self) -> None:
        # 1. Before the upgrade: pending 52, local metadata still targets 51.
        code, report = self.check_json()
        self.assertEqual(code, 1)
        self.assertEqual(report["target"], {"family": "52", "source": "pacman"})
        rows = {row["uuid"]: row for row in report["extensions"]}
        self.assertEqual(rows[self.uuid]["status"], "incompatible")
        self.assertEqual(rows["stable@test"]["status"], "compatible")
        self.assertEqual(rows["vendor@test"]["status"], "incompatible")

        # 2. Dry-run guard previews only the user extension, then guard snapshots and disables.
        self.assertEqual(self.run_cli("guard", "--dry-run"), 0)
        self.assertIn(
            "Would disable 1 enabled incompatible user extension", self.sandbox.stdout.getvalue()
        )
        self.assertEqual(self.sandbox.fake.enabled, {"dash@test", "stable@test", "vendor@test"})
        self.assertEqual(self.run_cli("guard"), 0)
        self.assertEqual(self.sandbox.fake.enabled, {"stable@test", "vendor@test"})
        self.assertEqual(set(self.runtime.store.load_ledger()), {self.uuid})
        snapshot = self.runtime.store.load_latest_snapshot()
        self.assertEqual(snapshot.kind, "guard")
        self.assertEqual(snapshot.target_family, "52")
        self.assertIn(self.uuid, snapshot.enabled_key.values)
        self.assertEqual(sum(url.count("uuid=") for url in self.sandbox.ego.urls), 3)
        # Dry-run guard and real guard did not query EGO at all.

        # 3. GNOME 52 arrives. The old installed copy of Dash is still metadata 51.
        self.sandbox.fake.shell_version = "52.1"
        self.sandbox.fake.pacman_rc = 1
        self.sandbox.fake.pacman_stdout = ""
        self.sandbox.fake.enabled.discard(self.uuid)
        code, report = self.check_json()
        self.assertEqual(code, 0)  # dash is known disabled; vendor is system-only
        rows = {row["uuid"]: row for row in report["extensions"]}
        self.assertIs(rows[self.uuid]["enabled"], False)
        self.assertEqual(rows["stable@test"]["status"], "compatible")
        self.assertEqual(rows["vendor@test"]["status"], "incompatible")

        # EGO has a release for 52, but the installed copy has not been updated yet.
        self.sandbox.ego.set_json(
            self.uuid, ego_payload(self.uuid, versions={"51": 10, "52": 12}, name="Dash")
        )
        self.assertEqual(self.run_cli("sync", "--dry-run"), 0)
        self.assertIn(
            "update available: release v12 supports GNOME Shell 52", self.sandbox.stdout.getvalue()
        )
        self.assertEqual(self.run_cli("sync"), 0)
        self.assertEqual(self.sandbox.fake.enabled, {"stable@test", "vendor@test"})
        self.assertEqual(set(self.runtime.store.load_ledger()), {self.uuid})
        self.assertNotIn(("gnome-extensions", "enable", self.uuid), self.sandbox.runner.commands())

        # 4. The user updates Dash. Local metadata now permits 52, so sync re-enables it.
        self.sandbox.add_extension(
            self.uuid, shell_versions=("51", "52"), name="Dash", version="12"
        )
        code, report = self.check_json()
        self.assertEqual(code, 0)
        rows = {row["uuid"]: row for row in report["extensions"]}
        self.assertEqual(rows[self.uuid]["status"], "compatible")
        self.assertTrue(rows[self.uuid]["guarded"])
        self.assertEqual(self.run_cli("sync", "--dry-run"), 0)
        self.assertIn("Would re-enable 1 guarded extension", self.sandbox.stdout.getvalue())
        self.assertEqual(self.run_cli("sync"), 0)
        self.assertEqual(self.sandbox.fake.enabled, {"dash@test", "stable@test", "vendor@test"})
        self.assertEqual(self.runtime.store.load_ledger(), {})
        self.assertEqual(self.runtime.store.load_latest_snapshot().id, snapshot.id)


if __name__ == "__main__":
    unittest.main()
