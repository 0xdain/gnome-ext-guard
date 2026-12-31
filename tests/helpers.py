"""Hermetic test doubles for desktop commands, HTTP, clock, and filesystem."""

from __future__ import annotations

import io
import json
import subprocess
import threading
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gnome_ext_guard.ego import EgoClient, HttpResponse
from gnome_ext_guard.runtime import Runtime
from gnome_ext_guard.state import StateStore
from gnome_ext_guard.system import (
    DISABLED_KEY,
    ENABLED_KEY,
    EXTENSIONS_DIR,
    VERSION_VALIDATION_KEY,
    SystemTools,
)


def completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


@dataclass
class Call:
    argv: tuple[str, ...]
    input: str | None
    timeout: float


class ScriptedRunner:
    """Records every system command and delegates to a handler."""

    def __init__(self, handler: Callable[[Sequence[str], str | None], Any]) -> None:
        self.handler = handler
        self.calls: list[Call] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        input: str | None = None,
        timeout: float = 10.0,
    ) -> subprocess.CompletedProcess[str]:
        normalized = tuple(argv)
        self.calls.append(Call(normalized, input, timeout))
        result = self.handler(normalized, input)
        if isinstance(result, BaseException):
            raise result
        return result

    def commands(self) -> list[tuple[str, ...]]:
        return [call.argv for call in self.calls]


@dataclass
class FakeDconf:
    dump_text: str = "[/]\nclock-format='24h'\n"
    enabled_raw: str | None = "['org.example.Extension@test']"
    disabled_raw: str | None = None
    version_validation_raw: str | None = None
    fail_read_keys_always: set[str] = field(default_factory=set)
    fail_load_times: int = 0
    fail_load_always: bool = False
    fail_reset_ext_times: int = 0
    fail_reset_ext_always: bool = False
    fail_write_keys_once: set[str] = field(default_factory=set)
    fail_write_keys_always: set[str] = field(default_factory=set)

    def _raw_for(self, path: str) -> str | None:
        if path == ENABLED_KEY:
            return self.enabled_raw
        if path == DISABLED_KEY:
            return self.disabled_raw
        if path == VERSION_VALIDATION_KEY:
            return self.version_validation_raw
        raise KeyError(path)

    def _set_raw(self, path: str, value: str | None) -> None:
        if path == ENABLED_KEY:
            self.enabled_raw = value
        elif path == DISABLED_KEY:
            self.disabled_raw = value
        elif path == VERSION_VALIDATION_KEY:
            self.version_validation_raw = value
        else:
            raise KeyError(path)

    def handle(self, argv: Sequence[str], input: str | None) -> subprocess.CompletedProcess[str]:
        if argv[0] == "dconf":
            action = argv[1]
            if action == "dump":
                if argv[2] != EXTENSIONS_DIR:
                    return completed(1, stderr="unsupported dump path")
                return completed(0, self.dump_text)
            if action == "read":
                path = argv[2]
                if path in self.fail_read_keys_always:
                    return completed(1, stderr=f"dconf read failed for {path}")
                try:
                    raw = self._raw_for(path)
                except KeyError:
                    return completed(1, stderr=f"unknown dconf key {path}")
                return completed(0, "" if raw is None else raw + "\n")
            if action == "write":
                path, value = argv[2], argv[3]
                if path in self.fail_write_keys_always:
                    return completed(1, stderr=f"write failed for {path}")
                if path in self.fail_write_keys_once:
                    self.fail_write_keys_once.remove(path)
                    return completed(1, stderr=f"transient write failure for {path}")
                try:
                    self._set_raw(path, value)
                except KeyError:
                    return completed(1, stderr=f"unknown dconf key {path}")
                return completed(0)
            if action == "reset":
                if argv[2] == "-f":
                    if self.fail_reset_ext_always:
                        return completed(1, stderr="reset failed")
                    if self.fail_reset_ext_times > 0:
                        self.fail_reset_ext_times -= 1
                        return completed(1, stderr="transient reset failure")
                    self.dump_text = ""
                    return completed(0)
                path = argv[2]
                try:
                    self._set_raw(path, None)
                except KeyError:
                    return completed(1, stderr=f"unknown dconf key {path}")
                return completed(0)
            if action == "load":
                if self.fail_load_always:
                    return completed(1, stderr="load failed")
                if self.fail_load_times > 0:
                    self.fail_load_times -= 1
                    return completed(1, stderr="transient load failure")
                self.dump_text = input or ""
                return completed(0)
            return completed(1, stderr=f"unsupported dconf action {action}")
        raise KeyError(argv[0])


@dataclass
class FakeSystem:
    shell_version: str = "51.2"
    pacman_available: bool = True
    pacman_rc: int = 1
    pacman_stdout: str = ""
    pacman_stderr: str = ""
    enabled: set[str] = field(default_factory=set)
    live_available: bool = True
    dconf: FakeDconf = field(default_factory=FakeDconf)
    enable_behavior: dict[str, str] = field(default_factory=dict)
    disable_behavior: dict[str, str] = field(default_factory=dict)
    shell_version_rc: int = 0

    def handle(self, argv: Sequence[str], input: str | None) -> subprocess.CompletedProcess[str]:
        argv = tuple(argv)
        command = argv[0]
        if command == "gnome-shell" and argv[1:] == ("--version",):
            if self.shell_version_rc:
                return completed(self.shell_version_rc, stderr="no display")
            return completed(0, f"GNOME Shell {self.shell_version}\n")
        if command == "gnome-extensions" and argv[1:] == ("version",):
            return completed(0, f"{self.shell_version}\n")
        if command == "pacman" and argv[1:] == ("-Qu",):
            return completed(self.pacman_rc, self.pacman_stdout, self.pacman_stderr)
        if command == "dconf":
            return self.dconf.handle(argv, input)
        if command == "gnome-extensions":
            action = argv[1]
            if action == "list":
                if not self.live_available:
                    return completed(1, stderr="Shell not reachable")
                flag = argv[2]
                if flag == "--enabled":
                    return completed(
                        0, "\n".join(sorted(self.enabled)) + ("\n" if self.enabled else "")
                    )
                if flag == "--active":
                    return completed(0, "")
                return completed(1, stderr=f"unsupported list flag {flag}")
            uuid = argv[2]
            if action == "disable":
                behavior = self.disable_behavior.get(uuid, "ok")
                if behavior == "fail":
                    return completed(1, stderr="extension refused disable")
                if behavior == "noop":
                    return completed(0)
                if behavior == "unavailable":
                    self.enabled.discard(uuid)
                    self.live_available = False
                    return completed(0)
                self.enabled.discard(uuid)
                return completed(0)
            if action == "enable":
                behavior = self.enable_behavior.get(uuid, "ok")
                if behavior == "fail":
                    return completed(1, stderr="extension refused enable")
                if behavior == "noop":
                    return completed(0)
                if behavior == "unavailable":
                    self.enabled.add(uuid)
                    self.live_available = False
                    return completed(0)
                self.enabled.add(uuid)
                return completed(0)
        return completed(127, stderr=f"unexpected command: {' '.join(argv)}")


class ScriptedEgo:
    """Thread-safe fake EGO transport keyed by UUID, with optional response queues."""

    def __init__(self) -> None:
        self.responses: dict[str, Any] = {}
        self.urls: list[str] = []
        self._lock = threading.Lock()

    def set_json(self, uuid: str, payload: Mapping[str, Any], status: int = 200) -> None:
        self.responses[uuid] = HttpResponse(
            status,
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json"},
        )

    def set_response(self, uuid: str, response: HttpResponse | list[HttpResponse]) -> None:
        self.responses[uuid] = response

    def __call__(self, url: str, timeout: float) -> HttpResponse:
        uuid = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("uuid", [""])[0]
        with self._lock:
            self.urls.append(url)
            response = self.responses.get(uuid)
            if isinstance(response, list):
                if len(response) > 1:
                    return response.pop(0)
                response = response[0]
        if response is None:
            return HttpResponse(404, b"<html>not found</html>", {"Content-Type": "text/html"})
        return response


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.value = start or datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        current = self.value
        self.value += timedelta(seconds=1)
        return current


class FakeTokens:
    def __init__(self) -> None:
        self.counter = 0

    def __call__(self, nbytes: int) -> str:
        self.counter += 1
        return format(self.counter, f"0{nbytes * 2}x")


class Sandbox:
    """Temporary XDG home with a fake desktop and a hermetic runtime factory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.user_data = root / "xdg-data"
        self.system_data = root / "system-data"
        self.state_home = root / "xdg-state"
        for path in (
            self.home,
            self.user_data / "gnome-shell" / "extensions",
            self.system_data / "gnome-shell" / "extensions",
            self.state_home,
        ):
            path.mkdir(parents=True, exist_ok=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.user_data),
            "XDG_DATA_DIRS": str(self.system_data),
            "XDG_STATE_HOME": str(self.state_home),
            "PATH": "/usr/bin:/bin",
            "NO_COLOR": "1",
        }
        self.fake = FakeSystem()
        self.runner = ScriptedRunner(self.fake.handle)
        self.ego = ScriptedEgo()
        self.clock = FakeClock()
        self.tokens = FakeTokens()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    @property
    def store(self) -> StateStore:
        return StateStore(self.state_home / "gnome-ext-guard", now=self.clock, token=self.tokens)

    @property
    def programs(self) -> set[str]:
        result = {"gnome-shell", "gnome-extensions", "dconf"}
        if self.fake.pacman_available:
            result.add("pacman")
        return result

    def which(self, program: str) -> str | None:
        return f"/usr/bin/{program}" if program in self.programs else None

    def runtime(self, *, color: bool = False) -> Runtime:
        env = dict(self.env)
        return Runtime(
            env=env,
            tools=SystemTools(self.runner, which=self.which),
            ego=EgoClient(
                self.ego,
                timeout=0.1,
                retries=1,
                max_workers=2,
                sleep=lambda _seconds: None,
            ),
            store=self.store,
            stdout=self.stdout,
            stderr=self.stderr,
            color=color,
        )

    def extension_dir(self, scope: str, dirname: str) -> Path:
        base = self.user_data if scope == "user" else self.system_data
        return base / "gnome-shell" / "extensions" / dirname

    def add_extension(
        self,
        uuid: str,
        *,
        shell_versions: Sequence[str] = ("51",),
        name: str | None = None,
        version: str = "1",
        scope: str = "user",
        metadata: Mapping[str, Any] | None = None,
        dirname: str | None = None,
    ) -> Path:
        directory = self.extension_dir(scope, dirname or uuid)
        directory.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {
            "uuid": uuid,
            "name": name or uuid,
            "description": "test extension",
            "version": version,
            "shell-version": list(shell_versions),
        }
        if metadata is not None:
            data = dict(metadata)
        (directory / "metadata.json").write_text(json.dumps(data), encoding="utf-8")
        return directory

    def write_raw_metadata(self, scope: str, dirname: str, raw: str) -> Path:
        directory = self.extension_dir(scope, dirname)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "metadata.json").write_text(raw, encoding="utf-8")
        return directory

    def set_enabled(self, *uuids: str) -> None:
        self.fake.enabled = set(uuids)

    def reset_io(self) -> None:
        self.stdout.seek(0)
        self.stdout.truncate(0)
        self.stderr.seek(0)
        self.stderr.truncate(0)


def ego_payload(
    uuid: str,
    *,
    versions: Mapping[str, int] | None = None,
    top_level_version: int = 99,
    name: str = "Test Extension",
) -> dict[str, Any]:
    version_map = {
        family: {"pk": 1000 + version, "version": version}
        for family, version in (versions or {}).items()
    }
    return {
        "uuid": uuid,
        "name": name,
        "creator": "tester",
        "creator_url": "/accounts/profile/tester",
        "pk": 42,
        "description": "fixture",
        "link": "/extension/42/test/",
        "icon": "/static/images/plugin.png",
        "screenshot": None,
        "shell_version_map": version_map,
        "downloads": 123,
        "url": None,
        "donation_urls": [],
        "version": top_level_version,
        "version_tag": 4242,
        "download_url": f"/download-extension/{uuid}.shell-extension.zip?version_tag=4242",
    }
