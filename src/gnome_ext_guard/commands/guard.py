"""Implementation of ``gnome-ext-guard guard``."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import PreflightError
from ..extensions import discover_extensions, local_supports
from ..models import LiveState, LocalExtension, PackageUpdate, ShellVersion
from ..render import plural
from ..runtime import Runtime, warn
from ..state import count_dconf_keys, isoformat_z
from .common import parse_target, pending_description, require_live_state


@dataclass(frozen=True)
class GuardOptions:
    target: str | None = None
    dry_run: bool = False


def _resolve_target(
    runtime: Runtime, requested: str | None
) -> tuple[ShellVersion, str, str, PackageUpdate | None]:
    normalized_requested = parse_target(requested) if requested is not None else None
    shell = runtime.tools.running_shell()
    pacman = runtime.tools.pacman_check()
    if pacman.error:
        warn(runtime, f"could not check pending upgrades with pacman -Qu: {pacman.error}")
    pending = pacman.shell_upgrade()
    if normalized_requested is not None:
        return shell, normalized_requested, "explicit", pending
    if pending is not None and pending.target_family is not None:
        return shell, pending.target_family, "pacman", pending
    if pending is not None:
        raise PreflightError(
            "could not derive a target family from pending package "
            f"{pending_description(pending)}; pass --target <version>"
        )
    raise PreflightError(
        "no pending gnome-shell upgrade was detected, so there is no future version to guard "
        "against. Pass --target <version> (for example: gnome-ext-guard guard --target 52)."
    )


def _candidates(
    extensions: list[LocalExtension],
    target: str,
    live: LiveState,
    ledger: dict[str, dict[str, object]],
) -> tuple[list[LocalExtension], list[LocalExtension]]:
    candidates: list[LocalExtension] = []
    unknown: list[LocalExtension] = []
    for ext in extensions:
        if ext.scope != "user" or ext.uuid not in live.enabled or ext.uuid in ledger:
            continue
        local = local_supports(ext, target)
        if local is False:
            candidates.append(ext)
        elif local is None:
            unknown.append(ext)
    return candidates, unknown


def run_guard(runtime: Runtime, options: GuardOptions) -> int:
    shell, target, source, pending = _resolve_target(runtime, options.target)
    if options.dry_run:
        live = require_live_state(runtime)
        ledger = runtime.store.load_ledger()
        extensions = discover_extensions(runtime.env)
        candidates, unknown = _candidates(extensions, target, live, ledger)
        for ext in unknown:
            warn(
                runtime,
                f"skipping {ext.uuid}: installed metadata does not declare usable shell versions",
            )
        _render_guard(
            runtime,
            shell=shell,
            target=target,
            source=source,
            pending=pending,
            live=live,
            candidates=candidates,
            unknown=unknown,
            disabled=(),
            failed=(),
            snapshot_id=None,
            snapshot_keys=None,
            dry_run=True,
        )
        return 0

    with runtime.store.lock():
        live = require_live_state(runtime)
        ledger = runtime.store.load_ledger()
        extensions = discover_extensions(runtime.env)
        candidates, unknown = _candidates(extensions, target, live, ledger)
        for ext in unknown:
            warn(
                runtime,
                f"skipping {ext.uuid}: installed metadata does not declare usable shell versions",
            )

        snapshot = runtime.store.create_snapshot(
            kind="guard",
            running=shell,
            target_family=target,
            tools=runtime.tools,
            ledger=ledger,
            observed_enabled=live.enabled,
            extensions=extensions,
        )
        disabled: list[LocalExtension] = []
        failed: list[tuple[LocalExtension, str]] = []
        for ext in candidates:
            entry: dict[str, object] = {
                "uuid": ext.uuid,
                "name": ext.name,
                "state": "disabling",
                "snapshot_id": snapshot.id,
                "target": target,
                "since": isoformat_z(runtime.store.now()),
                "extension_version": ext.version,
                "origin": "guard",
            }
            ledger[ext.uuid] = entry
            runtime.store.save_ledger(ledger)
            result = runtime.tools.disable_extension(ext.uuid)
            after = runtime.tools.live_state()
            if not after.available:
                ledger[ext.uuid] = entry
                runtime.store.save_ledger(ledger)
                failed.append(
                    (
                        ext,
                        "disable was requested but live state could not be verified: "
                        f"{after.detail}",
                    )
                )
                continue
            if ext.uuid in after.enabled:
                ledger.pop(ext.uuid, None)
                runtime.store.save_ledger(ledger)
                detail = (
                    result.describe_failure() if not result.ok else "extension is still enabled"
                )
                failed.append((ext, detail))
                continue
            entry["state"] = "disabled"
            ledger[ext.uuid] = entry
            runtime.store.save_ledger(ledger)
            disabled.append(ext)

        _render_guard(
            runtime,
            shell=shell,
            target=target,
            source=source,
            pending=pending,
            live=live,
            candidates=candidates,
            unknown=unknown,
            disabled=disabled,
            failed=failed,
            snapshot_id=snapshot.id,
            snapshot_keys=snapshot.dump,
            dry_run=False,
        )
        return 1 if failed else 0


def _render_guard(
    runtime: Runtime,
    *,
    shell: ShellVersion,
    target: str,
    source: str,
    pending: PackageUpdate | None,
    live: LiveState,
    candidates: list[LocalExtension],
    unknown: list[LocalExtension],
    disabled: list[LocalExtension],
    failed: list[tuple[LocalExtension, str]],
    snapshot_id: str | None,
    snapshot_keys: str | None,
    dry_run: bool,
) -> None:
    out = runtime.stdout
    source_label = {"explicit": "--target", "pacman": "pacman -Qu", "running": "running shell"}[
        source
    ]
    out.write(f"Running GNOME Shell: {shell.display} (family {shell.family})\n")
    if pending is not None:
        out.write(f"Pending gnome-shell upgrade: {pending_description(pending)} (pacman -Qu)\n")
    out.write(f"Guard target: {target} (source: {source_label})\n")
    if dry_run:
        out.write("Dry run: no files or extensions were changed.\n")
    elif snapshot_id is not None:
        key_count = count_dconf_keys(snapshot_keys or "")
        out.write(
            f"Snapshot saved: {snapshot_id} "
            f"({plural(key_count, 'dconf key')}, user settings and extension lists)\n"
        )
    out.write("\n")

    if dry_run:
        out.write(
            f"Would disable {plural(len(candidates), 'enabled incompatible user extension')} "
            f"for target {target}.\n"
        )
        for ext in candidates:
            out.write(f"  - {ext.name} ({ext.uuid})\n")
        if not candidates:
            out.write("  (none)\n")
        out.write("A complete snapshot would be saved before any disable command.\n")
    else:
        out.write(f"Disabled {plural(len(disabled), 'extension')}.\n")
        for ext in disabled:
            out.write(f"  - {ext.name} ({ext.uuid})\n")
        if failed:
            out.write(f"\nFailed to disable {plural(len(failed), 'extension')}:\n")
            for ext, detail in failed:
                out.write(f"  - {ext.name} ({ext.uuid}): {detail}\n")

    if unknown:
        count = plural(len(unknown), "enabled user extension")
        out.write(f"\nLeft untouched: {count} with unknown metadata.\n")
    if live.detail:
        out.write(f"Note: {live.detail}\n")
