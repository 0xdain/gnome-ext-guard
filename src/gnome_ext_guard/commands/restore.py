"""Implementation of ``gnome-ext-guard restore``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..errors import RestoreError, StateError
from ..extensions import discover_extensions, local_supports
from ..gvariant import format_string_array
from ..models import LocalExtension, Snapshot
from ..render import plural
from ..runtime import Runtime
from ..state import count_dconf_keys, isoformat_z
from ..system import DISABLED_KEY, ENABLED_KEY, EXTENSIONS_DIR


@dataclass(frozen=True)
class RestoreOptions:
    snapshot: str | None = None
    dry_run: bool = False


@dataclass
class RestorePlan:
    snapshot: Snapshot
    enabled: tuple[str, ...] | None
    disabled: tuple[str, ...] | None
    withheld: list[LocalExtension]
    ledger: dict[str, dict[str, object]]
    ledger_added: list[str]
    ledger_removed: list[str]


def _build_plan(
    snapshot: Snapshot,
    running_family: str,
    extensions: list[LocalExtension],
    now: datetime,
) -> RestorePlan:
    user_by_uuid = {ext.uuid: ext for ext in extensions if ext.scope == "user"}
    enabled: list[str] | None = (
        list(snapshot.enabled_key.values) if snapshot.enabled_key.values is not None else None
    )
    disabled: list[str] | None = (
        list(snapshot.disabled_key.values) if snapshot.disabled_key.values is not None else None
    )
    withheld: list[LocalExtension] = []
    withheld_uuids: set[str] = set()
    if enabled is not None:
        kept: list[str] = []
        for uuid in enabled:
            ext = user_by_uuid.get(uuid)
            if ext is not None and local_supports(ext, running_family) is False:
                if uuid not in withheld_uuids:
                    withheld.append(ext)
                    withheld_uuids.add(uuid)
                if disabled is None:
                    disabled = []
                if uuid not in disabled:
                    disabled.append(uuid)
            else:
                kept.append(uuid)
        enabled = kept

    ledger = {uuid: dict(entry) for uuid, entry in snapshot.ledger.items()}
    removed: list[str] = []
    added: list[str] = []
    if enabled is not None:
        enabled_set = set(enabled)
        for uuid in list(ledger):
            if uuid in enabled_set:
                ledger.pop(uuid)
                removed.append(uuid)
    for ext in withheld:
        if ext.uuid in ledger:
            continue
        ledger[ext.uuid] = {
            "uuid": ext.uuid,
            "name": ext.name,
            "state": "disabled",
            "snapshot_id": snapshot.id,
            "target": running_family,
            "since": isoformat_z(now),
            "extension_version": ext.version,
            "origin": "restore",
        }
        added.append(ext.uuid)
    return RestorePlan(
        snapshot=snapshot,
        enabled=tuple(enabled) if enabled is not None else None,
        disabled=tuple(disabled) if disabled is not None else None,
        withheld=withheld,
        ledger=ledger,
        ledger_added=added,
        ledger_removed=removed,
    )


def _apply_snapshot_data(
    runtime: Runtime,
    snapshot: Snapshot,
    enabled: tuple[str, ...] | None,
    disabled: tuple[str, ...] | None,
) -> str | None:
    reset = runtime.tools.dconf_reset(EXTENSIONS_DIR, recursive=True)
    if not reset.ok:
        return f"cannot reset {EXTENSIONS_DIR}: {reset.describe_failure()}"
    if snapshot.dump.strip():
        loaded = runtime.tools.dconf_load(EXTENSIONS_DIR, snapshot.dump)
        if not loaded.ok:
            return f"cannot load extension settings: {loaded.describe_failure()}"
    for path, label, values in (
        (DISABLED_KEY, "disabled-extensions", disabled),
        (ENABLED_KEY, "enabled-extensions", enabled),
    ):
        if values is None:
            result = runtime.tools.dconf_reset(path)
        else:
            result = runtime.tools.dconf_write(path, format_string_array(values))
        if not result.ok:
            return f"cannot restore {label}: {result.describe_failure()}"
    return None


def _select_snapshot(runtime: Runtime, requested: str | None) -> Snapshot:
    if requested is not None:
        return runtime.store.load_snapshot(requested)
    return runtime.store.load_latest_snapshot()


def run_restore(runtime: Runtime, options: RestoreOptions) -> int:
    shell = runtime.tools.running_shell()
    if options.dry_run:
        snapshot = _select_snapshot(runtime, options.snapshot)
        extensions = discover_extensions(runtime.env)
        plan = _build_plan(snapshot, shell.family, extensions, runtime.store.now())
        _render_restore(runtime, shell.family, plan, pre_restore_id=None, dry_run=True)
        return 0

    with runtime.store.lock():
        snapshot = _select_snapshot(runtime, options.snapshot)
        extensions = discover_extensions(runtime.env)
        plan = _build_plan(snapshot, shell.family, extensions, runtime.store.now())
        current_ledger = runtime.store.load_ledger()
        live = runtime.tools.live_state()
        automatic = runtime.store.create_snapshot(
            kind="pre-restore",
            running=shell,
            target_family=shell.family,
            tools=runtime.tools,
            ledger=current_ledger,
            observed_enabled=live.enabled if live.available else None,
            extensions=extensions,
        )

        error: str | None = None
        try:
            error = _apply_snapshot_data(runtime, snapshot, plan.enabled, plan.disabled)
            if error is None:
                runtime.store.save_ledger(plan.ledger)
        except Exception as exc:  # Roll back even for an unexpected local failure.
            error = f"unexpected restore failure: {exc}"

        if error is not None:
            rollback_error = _apply_snapshot_data(
                runtime,
                automatic,
                automatic.enabled_key.values,
                automatic.disabled_key.values,
            )
            ledger_rollback_error: str | None = None
            try:
                runtime.store.save_ledger(current_ledger)
            except StateError as exc:
                ledger_rollback_error = str(exc)
            message = f"restore failed: {error}. Pre-restore snapshot: {automatic.id}. "
            rollback_problems = [item for item in (rollback_error, ledger_rollback_error) if item]
            if rollback_problems:
                message += "Rollback also failed: " + "; ".join(rollback_problems) + "."
            else:
                message += "Previous state was restored."
            raise RestoreError(message)

        _render_restore(runtime, shell.family, plan, pre_restore_id=automatic.id, dry_run=False)
        return 0


def _format_list(values: tuple[str, ...] | None) -> str:
    if values is None:
        return "unset"
    return plural(len(values), "entry", "entries")


def _render_restore(
    runtime: Runtime,
    running_family: str,
    plan: RestorePlan,
    *,
    pre_restore_id: str | None,
    dry_run: bool,
) -> None:
    out = runtime.stdout
    snapshot = plan.snapshot
    out.write(f"Running GNOME Shell family: {running_family}\n")
    out.write(
        f"Snapshot: {snapshot.id} ({snapshot.kind}, created {snapshot.created_at}, "
        f"recorded GNOME Shell {snapshot.running_version})\n"
    )
    if dry_run:
        out.write("Dry run: no files or extensions were changed.\n")
    elif pre_restore_id is not None:
        out.write(f"Pre-restore snapshot saved: {pre_restore_id}\n")
    out.write("\n")

    prefix = "Would restore" if dry_run else "Restored"
    out.write(
        f"{prefix} {plural(count_dconf_keys(snapshot.dump), 'dconf key')} under {EXTENSIONS_DIR}\n"
    )
    out.write(f"enabled-extensions: {_format_list(plan.enabled)}\n")
    out.write(f"disabled-extensions: {_format_list(plan.disabled)}\n")

    if plan.withheld:
        verb = "Withholding" if dry_run else "Withheld"
        out.write(
            f"\n{verb} {plural(len(plan.withheld), 'incompatible user extension')} "
            f"for GNOME Shell {running_family}:\n"
        )
        for ext in plan.withheld:
            out.write(f"  - {ext.name} ({ext.uuid})\n")
        out.write(
            "These extensions remain guarded and can be re-enabled later with "
            "'gnome-ext-guard sync'.\n"
        )
    elif dry_run:
        out.write("\nNo restored user extension would be withheld as incompatible.\n")
    else:
        out.write("\nNo restored user extension was withheld as incompatible.\n")

    out.write(f"Guard ledger after restore: {plural(len(plan.ledger), 'guarded extension')}\n")
    if plan.ledger_added:
        out.write("  Added for later sync: " + ", ".join(plan.ledger_added) + "\n")
    if plan.ledger_removed:
        out.write(
            "  Released because restore enables them: " + ", ".join(plan.ledger_removed) + "\n"
        )
    if dry_run:
        out.write("\nNo pre-restore snapshot was written in dry-run mode.\n")
