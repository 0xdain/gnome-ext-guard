from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from gnome_ext_guard.cli import main
from tests.helpers import Sandbox, ego_payload

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "docs" / "check-output.schema.json"


def validate(
    instance: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$"
) -> list[str]:
    """Tiny Draft 2020-12 subset validator for the keywords used by our schema."""

    if "$ref" in schema:
        target: Any = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return validate(instance, target, root, path)
    errors: list[str] = []
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        checks = {
            "object": lambda value: isinstance(value, dict),
            "array": lambda value: isinstance(value, list),
            "string": lambda value: isinstance(value, str),
            "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
            "boolean": lambda value: isinstance(value, bool),
            "null": lambda value: value is None,
        }
        if not any(checks[item](instance) for item in types):
            return [f"{path}: expected {types}, got {type(instance).__name__}"]
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in {schema['enum']!r}")
    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required key {key!r}")
        if schema.get("additionalProperties") is False:
            for key in instance:
                if key not in properties:
                    errors.append(f"{path}: unexpected key {key!r}")
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate(value, properties[key], root, f"{path}.{key}"))
    if isinstance(instance, list) and "items" in schema:
        for index, value in enumerate(instance):
            errors.extend(validate(value, schema["items"], root, f"{path}[{index}]"))
    return errors


class CheckOutputSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.sandbox = Sandbox(Path(self.temp.name))
        self.runtime = self.sandbox.runtime()
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def assert_valid_report(self) -> dict:
        payload = json.loads(self.sandbox.stdout.getvalue())
        errors = validate(payload, self.schema, self.schema)
        self.assertEqual(errors, [])
        return payload

    def test_empty_report_matches_schema(self) -> None:
        code = main(["check", "--json", "--target", "52"], runtime=self.runtime)
        self.assertEqual(code, 0)
        payload = self.assert_valid_report()
        self.assertEqual(payload["extensions"], [])

    def test_full_report_with_every_field_shape_matches_schema(self) -> None:
        self.sandbox.fake.pacman_rc = 0
        self.sandbox.fake.pacman_stdout = "gnome-shell 1:51.2-1 -> 1:52.0-1\n"
        self.sandbox.fake.dconf.version_validation_raw = "true"
        self.sandbox.add_extension("dash@test", shell_versions=("51",), name="Dash", version="3")
        self.sandbox.add_extension("ok@test", shell_versions=("51", "52"), name="Okay")
        self.sandbox.add_extension(
            "sys@test", shell_versions=("52",), name="System", scope="system"
        )
        self.sandbox.write_raw_metadata("user", "broken@test", "{bad")
        self.sandbox.set_enabled("dash@test", "ok@test")
        self.sandbox.ego.set_json(
            "dash@test", ego_payload("dash@test", versions={"51": 3, "52": 4})
        )
        self.sandbox.ego.set_json("ok@test", ego_payload("ok@test", versions={"52": 2}))
        code = main(["check", "--json"], runtime=self.runtime)
        self.assertEqual(code, 1)
        payload = self.assert_valid_report()
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["version_validation"], {"disabled": True, "detail": None})
        self.assertEqual(
            {row["status"] for row in payload["extensions"]},
            {"update_available", "compatible", "unknown"},
        )

    def test_pacman_error_null_pending_and_explicit_target_match_schema(self) -> None:
        self.sandbox.fake.pacman_rc = 2
        self.sandbox.fake.pacman_stderr = "error: database locked"
        code = main(["check", "--json", "--target", "52"], runtime=self.runtime)
        self.assertEqual(code, 0)
        payload = self.assert_valid_report()
        self.assertIsNone(payload["pending_upgrade"])
        self.assertEqual(payload["target"]["source"], "explicit")
        self.assertFalse(payload["pacman"]["error"] is None)

    def test_schema_rejects_unexpected_shapes(self) -> None:
        self.assertTrue(validate({"schema_version": 2}, self.schema, self.schema))
        self.assertTrue(validate({"schema_version": 1, "extra": True}, self.schema, self.schema))


if __name__ == "__main__":
    unittest.main()
