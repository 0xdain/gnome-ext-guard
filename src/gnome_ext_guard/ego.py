"""Client for the public extensions.gnome.org JSON API."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import __version__
from .models import EgoResult

API_BASE = "https://extensions.gnome.org"
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """Minimal HTTP response consumed by :class:`EgoClient`."""

    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


Fetch = Callable[[str, float], HttpResponse]


def urllib_fetch(url: str, timeout: float, user_agent: str) -> HttpResponse:
    """Perform one HTTPS GET using only the standard library."""

    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": user_agent},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return HttpResponse(
                status=response.status,
                body=response.read(),
                headers=dict(response.headers.items()),
            )
    except urllib.error.HTTPError as exc:
        return HttpResponse(
            status=exc.code,
            body=exc.read(),
            headers=dict(exc.headers.items()) if exc.headers else {},
        )


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lower = name.lower()
    for key, value in headers.items():
        if key.lower() == lower:
            return value
    return None


class EgoClient:
    """Look up target-version compatibility without trusting ambiguous fields.

    ``shell_version_map`` membership is the only compatibility signal. The
    endpoint's top-level ``version`` and ``download_url`` can fall back to the
    newest release for an unsupported shell version.
    """

    def __init__(
        self,
        fetch: Fetch | None = None,
        *,
        timeout: float = 6.0,
        retries: int = 1,
        max_workers: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        user_agent: str | None = None,
    ) -> None:
        self.timeout = timeout
        self.retries = max(0, retries)
        self.max_workers = max(1, max_workers)
        self._sleep = sleep
        self._user_agent = user_agent or f"gnome-ext-guard/{__version__}"
        if fetch is None:
            self._fetch: Fetch = lambda url, request_timeout: urllib_fetch(
                url, request_timeout, self._user_agent
            )
        else:
            self._fetch = fetch

    def lookup(self, uuid: str, target_family: str) -> EgoResult:
        """Look up one extension UUID against a normalized shell family."""

        query = urllib.parse.urlencode({"uuid": uuid})
        url = f"{API_BASE}/extension-info/?{query}"
        detail = "request failed"
        for attempt in range(self.retries + 1):
            try:
                response = self._fetch(url, self.timeout)
            except Exception as exc:  # Network failures are non-fatal for the CLI.
                detail = f"request failed: {exc}"
                if attempt < self.retries:
                    self._sleep(0.25 * (2**attempt))
                    continue
                return EgoResult("unavailable", detail=detail)

            if response.status == 404:
                return EgoResult("unlisted")
            if response.status in RETRYABLE_STATUSES:
                detail = f"HTTP {response.status}"
                if attempt < self.retries:
                    self._sleep(self._retry_delay(response.headers, attempt))
                    continue
                return EgoResult("unavailable", detail=detail)
            if response.status != 200:
                return EgoResult("unavailable", detail=f"HTTP {response.status}")
            return self._parse(response.body, uuid, target_family)
        return EgoResult("unavailable", detail=detail)

    def lookup_many(self, uuids: Iterable[str], target_family: str) -> dict[str, EgoResult]:
        """Look up unique UUIDs concurrently while keeping the API load bounded."""

        unique = list(dict.fromkeys(uuids))
        if not unique:
            return {}
        workers = min(self.max_workers, len(unique))
        if workers == 1:
            return {uuid: self.lookup(uuid, target_family) for uuid in unique}

        results: dict[str, EgoResult] = {}
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ego") as pool:
            futures = {uuid: pool.submit(self.lookup, uuid, target_family) for uuid in unique}
            for uuid, future in futures.items():
                try:
                    results[uuid] = future.result()
                except Exception as exc:  # Defensive: keep one failure local.
                    results[uuid] = EgoResult("unavailable", detail=f"lookup failed: {exc}")
        return results

    @staticmethod
    def _retry_delay(headers: Mapping[str, str], attempt: int) -> float:
        retry_after = _header(headers, "Retry-After")
        if retry_after is not None:
            try:
                seconds = float(retry_after)
            except ValueError:
                seconds = -1
            if seconds >= 0:
                return min(seconds, 3.0)
        return 0.25 * (2**attempt)

    @staticmethod
    def _parse(body: bytes, uuid: str, target_family: str) -> EgoResult:
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return EgoResult("unavailable", detail="extensions.gnome.org returned invalid JSON")
        if not isinstance(data, dict):
            return EgoResult(
                "unavailable", detail="extensions.gnome.org returned an unexpected shape"
            )
        response_uuid = data.get("uuid")
        if response_uuid is not None and response_uuid != uuid:
            return EgoResult("unavailable", detail="extensions.gnome.org returned a different UUID")
        version_map = data.get("shell_version_map")
        if not isinstance(version_map, dict):
            return EgoResult("unavailable", detail="response has no valid shell_version_map")
        if target_family not in version_map:
            return EgoResult("incompatible")

        entry = version_map[target_family]
        if not isinstance(entry, dict):
            return EgoResult(
                "unavailable", detail=f"invalid shell_version_map entry for {target_family}"
            )
        version = entry.get("version")
        pk = entry.get("pk")
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or isinstance(pk, bool)
            or not isinstance(pk, int)
        ):
            return EgoResult(
                "unavailable", detail=f"invalid shell_version_map entry for {target_family}"
            )
        return EgoResult("compatible", version=version, pk=pk)
