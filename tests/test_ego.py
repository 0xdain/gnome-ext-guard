from __future__ import annotations

import json
import unittest
import urllib.parse
from pathlib import Path

from gnome_ext_guard.ego import EgoClient, HttpResponse
from tests.helpers import ScriptedEgo, ego_payload

FIXTURE = Path(__file__).parent / "fixtures" / "ego_dash_to_dock.json"


class EgoClientTests(unittest.TestCase):
    def test_live_schema_fixture_checks_only_shell_version_map(self) -> None:
        calls: list[str] = []
        body = FIXTURE.read_bytes()

        def fetch(url: str, timeout: float) -> HttpResponse:
            calls.append(url)
            return HttpResponse(200, body, {"Content-Type": "application/json"})

        client = EgoClient(fetch, sleep=lambda _: None)
        uuid = "dash-to-dock@micxgx.gmail.com"
        supported = client.lookup(uuid, "51")
        self.assertEqual(
            (supported.state, supported.version, supported.pk), ("compatible", 111, 79422)
        )
        unsupported = client.lookup(uuid, "52")
        self.assertEqual(unsupported.state, "incompatible")
        self.assertIsNone(unsupported.version)
        self.assertEqual(len(calls), 2)
        parsed = urllib.parse.urlsplit(calls[0])
        self.assertEqual(parsed.path, "/extension-info/")
        self.assertEqual(urllib.parse.parse_qs(parsed.query), {"uuid": [uuid]})
        self.assertNotIn("shell_version", parsed.query)

    def test_misleading_top_level_fields_do_not_imply_compatibility(self) -> None:
        transport = ScriptedEgo()
        uuid = "example@test"
        transport.set_json(uuid, ego_payload(uuid, versions={"51": 7}, top_level_version=999))
        result = EgoClient(transport, sleep=lambda _: None).lookup(uuid, "52")
        self.assertEqual(result.state, "incompatible")

    def test_404_is_unlisted_and_other_4xx_are_unavailable(self) -> None:
        transport = ScriptedEgo()
        transport.set_response("missing@test", HttpResponse(404, b"<html>gone</html>"))
        transport.set_response("bad@test", HttpResponse(400, b"<html>bad</html>"))
        client = EgoClient(transport, sleep=lambda _: None)
        self.assertEqual(client.lookup("missing@test", "51").state, "unlisted")
        self.assertEqual(client.lookup("bad@test", "51").state, "unavailable")

    def test_retries_transient_status_then_succeeds(self) -> None:
        sleeps: list[float] = []
        transport = ScriptedEgo()
        uuid = "retry@test"
        transport.set_response(
            uuid,
            [
                HttpResponse(503, b"down"),
                HttpResponse(200, json.dumps(ego_payload(uuid, versions={"51": 3})).encode()),
            ],
        )
        result = EgoClient(transport, retries=1, sleep=sleeps.append).lookup(uuid, "51")
        self.assertEqual(result.state, "compatible")
        self.assertEqual(result.version, 3)
        self.assertEqual(len(transport.urls), 2)
        self.assertEqual(sleeps, [0.25])

    def test_permanent_429_respects_capped_retry_after(self) -> None:
        sleeps: list[float] = []
        transport = ScriptedEgo()
        transport.set_response(
            "busy@test",
            [HttpResponse(429, b"slow", {"retry-after": "99"}), HttpResponse(429, b"slow")],
        )
        result = EgoClient(transport, retries=1, sleep=sleeps.append).lookup("busy@test", "51")
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.detail, "HTTP 429")
        self.assertEqual(sleeps, [3.0])

    def test_network_exception_is_non_fatal(self) -> None:
        sleeps: list[float] = []

        def fetch(url: str, timeout: float) -> HttpResponse:
            raise OSError("network is unreachable")

        result = EgoClient(fetch, retries=1, sleep=sleeps.append).lookup("offline@test", "51")
        self.assertEqual(result.state, "unavailable")
        self.assertIn("network is unreachable", result.detail or "")
        self.assertEqual(len(sleeps), 1)

    def test_malformed_payloads_are_unavailable(self) -> None:
        cases = [
            (b"not json", "invalid JSON"),
            (b"[]", "unexpected shape"),
            (json.dumps({"uuid": "x@test"}).encode(), "shell_version_map"),
            (json.dumps({"uuid": "x@test", "shell_version_map": []}).encode(), "shell_version_map"),
            (
                json.dumps({"uuid": "other@test", "shell_version_map": {}}).encode(),
                "different UUID",
            ),
            (
                json.dumps({"uuid": "x@test", "shell_version_map": {"51": "nope"}}).encode(),
                "invalid shell_version_map entry",
            ),
            (
                json.dumps(
                    {"uuid": "x@test", "shell_version_map": {"51": {"pk": True, "version": 1}}}
                ).encode(),
                "invalid shell_version_map entry",
            ),
            (
                json.dumps(
                    {"uuid": "x@test", "shell_version_map": {"51": {"pk": 1, "version": "1"}}}
                ).encode(),
                "invalid shell_version_map entry",
            ),
        ]
        for body, expected in cases:
            with self.subTest(body=body):
                result = EgoClient(lambda url, timeout, b=body: HttpResponse(200, b)).lookup(
                    "x@test", "51"
                )
                self.assertEqual(result.state, "unavailable")
                self.assertIn(expected, result.detail or "")

    def test_lookup_many_deduplicates(self) -> None:
        transport = ScriptedEgo()
        for uuid, version in (("one@test", 5), ("two@test", 6), ("three@test", 7)):
            transport.set_json(uuid, ego_payload(uuid, versions={"51": version}))
        client = EgoClient(transport, max_workers=3, sleep=lambda _: None)
        results = client.lookup_many(["one@test", "two@test", "one@test", "three@test"], "51")
        self.assertEqual(set(results), {"one@test", "two@test", "three@test"})
        self.assertEqual({item.version for item in results.values()}, {5, 6, 7})
        self.assertEqual(len(transport.urls), 3)


if __name__ == "__main__":
    unittest.main()
