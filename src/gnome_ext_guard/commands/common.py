"""Helpers shared by command workflows."""

from __future__ import annotations

from ..errors import PreflightError
from ..models import ExtensionStatus, LiveState, PackageUpdate
from ..runtime import Runtime
from ..versions import VersionError, normalize_target

RISKY_STATUSES: frozenset[ExtensionStatus] = frozenset({"update_available", "incompatible"})


def parse_target(value: str) -> str:
    try:
        return normalize_target(value)
    except VersionError as exc:
        raise PreflightError(str(exc)) from exc


def require_live_state(runtime: Runtime) -> LiveState:
    state = runtime.tools.live_state()
    if not state.available:
        detail = state.detail or "GNOME Shell did not respond"
        raise PreflightError(
            "cannot inspect enabled extensions without a reachable GNOME session "
            f"({detail}). Open a terminal in your GNOME desktop session and run the command again."
        )
    return state


def pending_description(pending: PackageUpdate) -> str:
    return f"{pending.name} {pending.old_version} -> {pending.new_version}"


def status_label(status: ExtensionStatus) -> str:
    return status.replace("_", " ")
