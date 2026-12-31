"""Adapters for pacman, dconf, and the gnome-extensions CLI."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

from .errors import PreflightError
from .models import LiveState, PacmanCheck, ShellVersion, ToolResult, VersionValidationState
from .versions import (
    VersionError,
    family_from_running_version,
    parse_pacman_updates,
)

COMMAND_TIMEOUT = 10.0
MUTATION_TIMEOUT = 20.0
EXTENSIONS_DIR = "/org/gnome/shell/extensions/"
ENABLED_KEY = "/org/gnome/shell/enabled-extensions"
DISABLED_KEY = "/org/gnome/shell/disabled-extensions"
VERSION_VALIDATION_KEY = "/org/gnome/shell/disable-extension-version-validation"


class Runner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        input: str | None = None,
        timeout: float = COMMAND_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]: ...


class SubprocessRunner:
    """Run commands without a shell, with a predictable C locale."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = dict(os.environ if env is None else env)
        self._env["LC_ALL"] = "C"

    def run(
        self,
        argv: Sequence[str],
        *,
        input: str | None = None,
        timeout: float = COMMAND_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv),
            input=input,
            text=True,
            capture_output=True,
            timeout=timeout,
            env=self._env,
            check=False,
        )


class SystemTools:
    """Typed, testable wrappers around the external desktop utilities."""

    def __init__(
        self,
        runner: Runner | None = None,
        *,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._runner = runner or SubprocessRunner()
        self._which = which

    def _run(
        self,
        argv: Sequence[str],
        *,
        input: str | None = None,
        timeout: float = COMMAND_TIMEOUT,
    ) -> ToolResult:
        try:
            completed = self._runner.run(argv, input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            return ToolResult(None, error=f"{argv[0]} timed out after {timeout:g}s")
        except FileNotFoundError:
            return ToolResult(None, error=f"{argv[0]} is not installed")
        except OSError as exc:
            return ToolResult(None, error=f"could not run {argv[0]}: {exc}")
        return ToolResult(
            completed.returncode,
            completed.stdout or "",
            completed.stderr or "",
        )

    def running_shell(self) -> ShellVersion:
        """Return the running GNOME Shell version from gnome-shell or gnome-extensions."""

        attempts: list[str] = []
        commands: list[list[str]] = []
        if self._which("gnome-shell"):
            commands.append(["gnome-shell", "--version"])
        if self._which("gnome-extensions"):
            commands.append(["gnome-extensions", "version"])
        if not commands:
            raise PreflightError("neither gnome-shell nor gnome-extensions is installed")

        for argv in commands:
            result = self._run(argv)
            if not result.ok:
                attempts.append(f"{argv[0]}: {result.describe_failure()}")
                continue
            try:
                return family_from_running_version(result.stdout or result.stderr)
            except VersionError as exc:
                attempts.append(f"{argv[0]}: {exc}")
        raise PreflightError(
            "cannot determine the running GNOME Shell version (" + "; ".join(attempts) + ")"
        )

    def pacman_check(self) -> PacmanCheck:
        """Check pending upgrades when pacman exists; never fail the whole command."""

        if not self._which("pacman"):
            return PacmanCheck(available=False)
        result = self._run(["pacman", "-Qu"])
        if result.error is not None:
            return PacmanCheck(available=True, error=result.error)
        updates = parse_pacman_updates(result.stdout)
        if result.ok or updates:
            return PacmanCheck(available=True, updates=updates)
        if result.returncode == 1 and not (result.stderr or "").strip():
            return PacmanCheck(available=True)
        return PacmanCheck(available=True, error=result.describe_failure())

    def dconf_dump(self, path: str = EXTENSIONS_DIR) -> ToolResult:
        return self._run(["dconf", "dump", path])

    def dconf_read(self, path: str) -> tuple[ToolResult, bool, str]:
        """Return ``(result, is_set, raw_value)`` for a dconf key."""

        result = self._run(["dconf", "read", path])
        if not result.ok:
            return result, False, ""
        raw = (result.stdout or "").rstrip("\n")
        return result, raw != "", raw

    def version_validation(self) -> VersionValidationState:
        """Read ``org.gnome.shell disable-extension-version-validation`` defensively."""

        result, is_set, raw = self.dconf_read(VERSION_VALIDATION_KEY)
        if not result.ok:
            return VersionValidationState(None, detail=result.describe_failure())
        if not is_set:
            return VersionValidationState(False)
        value = raw.strip()
        if value in {"@b true", "true"}:
            return VersionValidationState(True)
        if value in {"@b false", "false"}:
            return VersionValidationState(False)
        return VersionValidationState(
            None, detail=f"unexpected value for disable-extension-version-validation: {raw!r}"
        )

    def dconf_write(self, path: str, value: str) -> ToolResult:
        return self._run(["dconf", "write", path, value])

    def dconf_reset(self, path: str, *, recursive: bool = False) -> ToolResult:
        argv = ["dconf", "reset"]
        if recursive:
            argv.append("-f")
        argv.append(path)
        return self._run(argv)

    def dconf_load(self, path: str, data: str) -> ToolResult:
        return self._run(["dconf", "load", path], input=data)

    def enable_extension(self, uuid: str) -> ToolResult:
        return self._run(["gnome-extensions", "enable", uuid], timeout=MUTATION_TIMEOUT)

    def disable_extension(self, uuid: str) -> ToolResult:
        return self._run(["gnome-extensions", "disable", uuid], timeout=MUTATION_TIMEOUT)

    @staticmethod
    def _parse_uuid_lines(stdout: str) -> frozenset[str]:
        return frozenset(line.strip() for line in stdout.splitlines() if line.strip())

    def live_state(self) -> LiveState:
        """Return the union of enabled and active extensions from the running Shell."""

        if not self._which("gnome-extensions"):
            return LiveState(False, detail="gnome-extensions is not installed")
        enabled = self._run(["gnome-extensions", "list", "--enabled"])
        active = self._run(["gnome-extensions", "list", "--active"])
        if not enabled.ok and not active.ok:
            detail = enabled.describe_failure()
            active_detail = active.describe_failure()
            if active_detail != detail:
                detail = f"{detail}; {active_detail}"
            return LiveState(False, detail=detail)

        uuids: set[str] = set()
        detail: str | None = None
        if enabled.ok:
            uuids.update(self._parse_uuid_lines(enabled.stdout))
        else:
            detail = f"could not list enabled extensions: {enabled.describe_failure()}"
        if active.ok:
            uuids.update(self._parse_uuid_lines(active.stdout))
        elif detail is None:
            detail = f"could not list active extensions: {active.describe_failure()}"
        return LiveState(True, frozenset(uuids), detail)
