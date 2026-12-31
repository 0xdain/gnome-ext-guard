"""Typed domain models shared by commands, adapters, and renderers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Scope = Literal["user", "system"]
ExtensionStatus = Literal["compatible", "update_available", "incompatible", "unknown"]
EgoState = Literal["compatible", "incompatible", "unlisted", "unavailable", "not_checked"]


@dataclass(frozen=True, slots=True)
class ShellVersion:
    """A running GNOME Shell version and the family key used by extensions."""

    display: str
    family: str


@dataclass(frozen=True, slots=True)
class PackageUpdate:
    """One pending package upgrade reported by pacman."""

    name: str
    old_version: str
    new_version: str
    target_family: str | None


@dataclass(frozen=True, slots=True)
class PacmanCheck:
    """Result of an optional pending-upgrade check."""

    available: bool
    updates: tuple[PackageUpdate, ...] = ()
    error: str | None = None

    def shell_upgrade(self) -> PackageUpdate | None:
        for update in self.updates:
            if update.name == "gnome-shell":
                return update
        return None


@dataclass(frozen=True, slots=True)
class LocalExtension:
    """An extension discovered on disk."""

    uuid: str
    name: str
    version: str | None
    shell_versions: tuple[str, ...]
    path: Path
    scope: Scope
    metadata_error: str | None = None


@dataclass(frozen=True, slots=True)
class EgoResult:
    """Compatibility information from extensions.gnome.org for one target family."""

    state: EgoState
    version: int | None = None
    pk: int | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class Assessment:
    """Combined local and online assessment for one extension."""

    extension: LocalExtension
    local_supports: bool | None
    ego: EgoResult
    status: ExtensionStatus
    enabled: bool | None = None
    guarded: bool = False


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Result of a non-interactive system command."""

    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.returncode == 0

    def describe_failure(self) -> str:
        if self.error:
            return self.error
        detail = self.stderr.strip() or self.stdout.strip()
        if detail:
            return detail
        return f"command exited with status {self.returncode}"


@dataclass(frozen=True, slots=True)
class LiveState:
    """Currently enabled extensions reported by the running GNOME Shell."""

    available: bool
    enabled: frozenset[str] = frozenset()
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class VersionValidationState:
    """Whether GNOME Shell's extension version validation is bypassed.

    ``disabled`` is ``None`` when the dconf key could not be read or parsed.
    An explicitly unset key means validation is enabled (the GNOME default).
    """

    disabled: bool | None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class DconfKey:
    """A backed-up dconf key: presence, raw text, and parsed string-array value."""

    is_set: bool
    raw: str | None
    values: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A validated, checksum-verified snapshot."""

    id: str
    kind: str
    created_at: str
    running_version: str
    running_family: str
    target_family: str | None
    dump: str
    enabled_key: DconfKey
    disabled_key: DconfKey
    ledger: dict[str, dict[str, object]] = field(default_factory=dict)
    manifest: dict[str, object] = field(default_factory=dict)
