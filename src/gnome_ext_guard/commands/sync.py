"""Implementation of ``gnome-ext-guard sync``."""

from __future__ import annotations

from dataclasses import dataclass

from ..extensions import discover_extensions, local_supports
from ..models import EgoResult, LiveState, LocalExtension, ShellVersion
from ..render import plural
from ..runtime import Runtime
from .common import require_live_state


@dataclass(frozen=True)
class SyncOptions:
    dry_run: bool = False


@dataclass
class SyncItem:
    uuid: str
    name: str
    action: str
    reason: str | None = None
    extension: LocalExtension | None = None


def _plan_sync(
    runtime: Runtime,
    ledger: dict[str, dict[str, object]],
    extensions: list[LocalExtension],
    live: LiveState,
    running_family: str,
) -> list[SyncItem]:
    by_uuid = {ext.uuid: ext for ext in extensions}
    items: list[SyncItem] = []
    needs_ego: list[SyncItem] = []
    for uuid, entry in sorted(ledger.items()):
        name = str(entry.get("name") or uuid)
        ext = by_uuid.get(uuid)
        if ext is None or ext.scope != "user":
            items.append(
                SyncItem(uuid, name, "release_missing", "no longer installed as a user extension")
            )
            continue
        if uuid in live.enabled:
            items.append(SyncItem(uuid, ext.name, "release_enabled", "already enabled"))
            continue
        local = local_supports(ext, running_family)
        if local is True:
            items.append(SyncItem(uuid, ext.name, "enable", extension=ext))
            continue
        if local is None:
            items.append(
                SyncItem(
                    uuid,
                    ext.name,
                    "remain",
                    "installed metadata is unreadable or declares no usable shell versions",
                    ext,
                )
            )
            continue
        item = SyncItem(uuid, ext.name, "remain", None, ext)
        items.append(item)
        needs_ego.append(item)

    ego_results = runtime.ego.lookup_many([item.uuid for item in needs_ego], running_family)
    for item in needs_ego:
        ego = ego_results.get(item.uuid, EgoResult("not_checked"))
        if ego.state == "compatible":
            item.reason = (
                f"update available: release v{ego.version} supports GNOME Shell {running_family}; "
                f"update {item.name}, then run 'gnome-ext-guard sync' again"
            )
        elif ego.state == "incompatible":
            item.reason = (
                f"installed metadata does not support GNOME Shell {running_family}, and "
                "extensions.gnome.org has no compatible release yet"
            )
        elif ego.state == "unlisted":
            item.reason = (
                f"installed metadata does not support GNOME Shell {running_family}; "
                "extension is not listed on extensions.gnome.org"
            )
        else:
            item.reason = (
                f"installed metadata does not support GNOME Shell {running_family}; "
                "online update status is unavailable"
            )
    return items


def run_sync(runtime: Runtime, options: SyncOptions) -> int:
    ledger = runtime.store.load_ledger()
    if not ledger:
        if options.dry_run:
            runtime.stdout.write("Dry run: no files or extensions were changed.\n")
        runtime.stdout.write("No guarded extensions to sync.\n")
        return 0

    shell = runtime.tools.running_shell()
    if options.dry_run:
        live = require_live_state(runtime)
        extensions = discover_extensions(runtime.env)
        items = _plan_sync(runtime, ledger, extensions, live, shell.family)
        _render_sync(
            runtime,
            shell,
            items,
            reenabled=(),
            failed=(),
            dry_run=True,
        )
        return 0

    with runtime.store.lock():
        ledger = runtime.store.load_ledger()
        if not ledger:
            runtime.stdout.write("No guarded extensions to sync.\n")
            return 0
        live = require_live_state(runtime)
        extensions = discover_extensions(runtime.env)
        items = _plan_sync(runtime, ledger, extensions, live, shell.family)

        remaining_ledger: dict[str, dict[str, object]] = {}
        for item in items:
            if item.action == "remain":
                remaining_ledger[item.uuid] = ledger[item.uuid]

        reenabled: list[SyncItem] = []
        failed: list[tuple[SyncItem, str]] = []
        for item in items:
            if item.action != "enable":
                continue
            result = runtime.tools.enable_extension(item.uuid)
            after = runtime.tools.live_state()
            if after.available and item.uuid in after.enabled:
                reenabled.append(item)
                continue
            remaining_ledger[item.uuid] = ledger[item.uuid]
            if after.available:
                detail = (
                    result.describe_failure()
                    if not result.ok
                    else "extension was not reported as enabled after enabling"
                )
            else:
                detail = f"could not verify extension state: {after.detail}"
            if result.ok:
                rollback = runtime.tools.disable_extension(item.uuid)
                if rollback.ok:
                    detail += "; rolled back to disabled"
                else:
                    detail += f"; rollback failed: {rollback.describe_failure()}"
            failed.append((item, detail))

        runtime.store.save_ledger(remaining_ledger)
        _render_sync(runtime, shell, items, reenabled=reenabled, failed=failed, dry_run=False)
        return 1 if failed else 0


def _render_sync(
    runtime: Runtime,
    shell: ShellVersion,
    items: list[SyncItem],
    *,
    reenabled: list[SyncItem],
    failed: list[tuple[SyncItem, str]],
    dry_run: bool,
) -> None:
    out = runtime.stdout
    out.write(f"Running GNOME Shell: {shell.display} (family {shell.family})\n")
    if dry_run:
        out.write("Dry run: no files or extensions were changed.\n")
    out.write("\n")

    released = [item for item in items if item.action in {"release_enabled", "release_missing"}]
    eligible = [item for item in items if item.action == "enable"]
    remaining = [item for item in items if item.action == "remain"]

    if dry_run and eligible:
        out.write(f"Would re-enable {plural(len(eligible), 'guarded extension')}:\n")
        for item in eligible:
            out.write(f"  - {item.name} ({item.uuid})\n")
    if reenabled:
        out.write(f"Re-enabled {plural(len(reenabled), 'extension')}:\n")
        for item in reenabled:
            out.write(f"  - {item.name} ({item.uuid})\n")
    if released:
        verb = "Would release" if dry_run else "Released"
        out.write(f"{verb} {plural(len(released), 'ledger entry', 'ledger entries')}:\n")
        for item in released:
            out.write(f"  - {item.name} ({item.uuid}): {item.reason}\n")
    if remaining:
        out.write(f"Still guarded: {plural(len(remaining), 'extension')}\n")
        for item in remaining:
            out.write(f"  - {item.name} ({item.uuid}): {item.reason}\n")
    if failed:
        out.write(f"Failed to re-enable {plural(len(failed), 'extension')}:\n")
        for item, detail in failed:
            out.write(f"  - {item.name} ({item.uuid}): {detail}\n")

    if not (released or eligible or remaining or failed):
        out.write("No guarded extensions needed attention.\n")
    elif (dry_run and not eligible and not released) or (
        not dry_run and not reenabled and not failed and not remaining
    ):
        out.write("\nNo guarded extension is eligible to be re-enabled yet.\n")
