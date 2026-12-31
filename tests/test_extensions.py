from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gnome_ext_guard.extensions import discover_extensions, local_supports
from gnome_ext_guard.models import LocalExtension
from tests.helpers import Sandbox


class DiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_discovers_user_and_system_and_user_shadows_system(self) -> None:
        self.sandbox.add_extension(
            "system@test", shell_versions=("51",), name="System", scope="system"
        )
        self.sandbox.add_extension(
            "shared@test", shell_versions=("51",), name="System copy", scope="system"
        )
        self.sandbox.add_extension(
            "shared@test", shell_versions=("51",), name="User copy", scope="user"
        )
        found = discover_extensions(self.sandbox.env)
        by_uuid = {ext.uuid: ext for ext in found}
        self.assertEqual(set(by_uuid), {"shared@test", "system@test"})
        self.assertEqual(by_uuid["shared@test"].scope, "user")
        self.assertEqual(by_uuid["shared@test"].name, "User copy")
        self.assertEqual(by_uuid["system@test"].scope, "system")
        self.assertEqual([ext.scope for ext in found], ["user", "system"])

    def test_invalid_metadata_is_reported_not_dropped(self) -> None:
        self.sandbox.write_raw_metadata("user", "broken@test", "{not json")
        self.sandbox.write_raw_metadata("user", "list@test", "[]")
        self.sandbox.add_extension(
            "mismatch@test",
            metadata={"uuid": "other@test", "name": "Mismatch", "shell-version": ["51"]},
        )
        self.sandbox.add_extension("noversions@test", shell_versions=())
        found = {ext.uuid: ext for ext in discover_extensions(self.sandbox.env)}
        self.assertIn("not valid JSON", found["broken@test"].metadata_error or "")
        self.assertIn("JSON object", found["list@test"].metadata_error or "")
        self.assertIn("does not match", found["mismatch@test"].metadata_error or "")
        self.assertIsNone(found["noversions@test"].metadata_error)
        self.assertEqual(found["noversions@test"].shell_versions, ())

    def test_metadata_fields_tolerate_odd_types(self) -> None:
        self.sandbox.add_extension(
            "odd@test",
            metadata={
                "uuid": "odd@test",
                "name": "  ",
                "version": 7,
                "shell-version": ["51", 3, None],
            },
        )
        ext = discover_extensions(self.sandbox.env)[0]
        self.assertEqual(ext.name, "odd@test")
        self.assertEqual(ext.version, "7")
        self.assertEqual(ext.shell_versions, ("51",))

    def test_hidden_directories_are_ignored(self) -> None:
        self.sandbox.extension_dir("user", ".hidden").mkdir(parents=True)
        self.assertEqual(discover_extensions(self.sandbox.env), [])

    def test_relative_xdg_paths_are_ignored(self) -> None:
        env = dict(self.sandbox.env)
        env["XDG_DATA_HOME"] = "relative/path"
        env["XDG_DATA_DIRS"] = "relative"  # falls back to /usr/local:/usr, not the sandbox
        self.sandbox.add_extension("user@test")
        found = discover_extensions(env)
        self.assertEqual([ext.uuid for ext in found if ext.uuid == "user@test"], [])


class LocalSupportTests(unittest.TestCase):
    def extension(self, versions: tuple[str, ...], error: str | None = None) -> LocalExtension:
        return LocalExtension(
            uuid="x@test",
            name="X",
            version=None,
            shell_versions=versions,
            path=Path("/unused"),
            scope="user",
            metadata_error=error,
        )

    def test_matching_and_non_matching(self) -> None:
        self.assertTrue(local_supports(self.extension(("50", "51", "52")), "52"))
        self.assertFalse(local_supports(self.extension(("50", "51")), "52"))
        self.assertTrue(local_supports(self.extension(("3.38",)), "3.38"))

    def test_unknown_is_distinct_from_false(self) -> None:
        self.assertIsNone(local_supports(self.extension(()), "52"))
        self.assertIsNone(local_supports(self.extension(("garbage",)), "52"))
        self.assertIsNone(local_supports(self.extension(("51",), error="broken"), "52"))
        self.assertFalse(local_supports(self.extension(("garbage", "51")), "52"))


if __name__ == "__main__":
    unittest.main()
