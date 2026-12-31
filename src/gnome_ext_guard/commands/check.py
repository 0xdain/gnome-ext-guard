"""Implementation of ``gnome-ext-guard check``."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import StateError
from ..extensions import discover_extensions, local_supports
from ..models import (
    Assessment,
    EgoResult,
    ExtensionStatus,
    LiveState,
    LocalExtension,
    PackageUpdate,
    PacmanCheck,
    ShellVersion,
    VersionValidationState,
)
from ..render import ego_cell, plural, render_table, styled, tri_yes_no, write_json
from ..runtime import Runtime, warn
from ..state import isoformat_z
from .common import RISKY_STATUSES, parse_target, pending_description, status_label


@dataclass(frozen=True)
class CheckOptions:
    target: str | None = None
    json_output: bool = False


def _pending_payload(pending: PackageUpdate | None) -> dict[str, object] | None:
    if pending is None:
        return None
    return {
        "package": pending.name,
        "from": pending.old_version,
        "to": pending.new_version,
        "target_family": pending.target_family,
    }


def _resolve_target(
    runtime: Runtime, requested: str | None, shell: ShellVersion, pacman: PacmanCheck
) -> tuple[str, str, PackageUpdate | None]:
    pending = pacman.shell_upgrade()
    if requested is not None:
        return parse_target(requested), "explicit", pending
    if pending is not None:
        if pending.target_family is not None:
            return pending.target_family, "pacman", pending
        warn(
            runtime,
            f"could not derive a GNOME family from pending package {pending_description(pending)}; "
            f"using the running family {shell.family}. Pass --target to override.",
        )
    return shell.family, "running", pending


def _assess(
    extension: LocalExtension,
    target: str,
    ego: EgoResult,
    enabled: bool | None,
    guarded: bool,
) -> Assessment:
    local = local_supports(extension, target)
    if local is True:
        status: ExtensionStatus = "compatible"
    elif local is None:
        status = "unknown"
    elif ego.state == "compatible":
        status = "update_available"
    else:
        status = "incompatible"
    return Assessment(
        extension=extension,
        local_supports=local,
        ego=ego,
        status=status,
        enabled=enabled,
        guarded=guarded,
    )


def _extension_payload(assessment: Assessment) -> dict[str, object]:
    ext = assessment.extension
    ego = assessment.ego
    return {
        "uuid": ext.uuid,
        "name": ext.name,
        "source": ext.scope,
        "version": ext.version,
        "shell_versions": list(ext.shell_versions),
        "local_supports_target": assessment.local_supports,
        "ego": {
            "state": ego.state,
            "version": ego.version,
            "pk": ego.pk,
            "detail": ego.detail,
        },
        "status": assessment.status,
        "enabled": assessment.enabled,
        "guarded": assessment.guarded,
        "metadata_error": ext.metadata_error,
    }


def run_check(runtime: Runtime, options: CheckOptions) -> int:
    shell = runtime.tools.running_shell()
    pacman = runtime.tools.pacman_check()
    if pacman.error:
        warn(runtime, f"could not check pending upgrades with pacman -Qu: {pacman.error}")
    target, source, pending = _resolve_target(runtime, options.target, shell, pacman)

    extensions = discover_extensions(runtime.env)
    live = runtime.tools.live_state()
    if not live.available:
        warn(runtime, f"live extension state is unavailable: {live.detail}")
    version_validation = runtime.tools.version_validation()
    if version_validation.disabled is True:
        warn(
            runtime,
            "GNOME Shell extension version validation is disabled "
            "(org.gnome.shell disable-extension-version-validation=true); incompatible "
            "extensions may load without Shell's normal version check. gnome-ext-guard's "
            "own compatibility decisions still use each extension's installed metadata.",
        )

    try:
        ledger = runtime.store.load_ledger()
    except StateError as exc:
        warn(runtime, f"could not read guard ledger: {exc}")
        ledger = {}

    ego_results = runtime.ego.lookup_many([ext.uuid for ext in extensions], target)
    assessments: list[Assessment] = []
    for ext in extensions:
        ego = ego_results.get(
            ext.uuid, EgoResult("not_checked", detail="lookup did not return a result")
        )
        enabled = (ext.uuid in live.enabled) if live.available else None
        assessments.append(_assess(ext, target, ego, enabled, ext.uuid in ledger))

    findings = [
        assessment
        for assessment in assessments
        if assessment.extension.scope == "user"
        and assessment.status in RISKY_STATUSES
        and assessment.enabled is not False
    ]

    if options.json_output:
        payload = {
            "schema_version": 1,
            "generated_at": isoformat_z(runtime.store.now()),
            "running": {"version": shell.display, "family": shell.family},
            "pending_upgrade": _pending_payload(pending),
            "pacman": {"available": pacman.available, "error": pacman.error},
            "target": {"family": target, "source": source},
            "live_state": {"available": live.available, "detail": live.detail},
            "version_validation": {
                "disabled": version_validation.disabled,
                "detail": version_validation.detail,
            },
            "extensions": [_extension_payload(item) for item in assessments],
            "summary": {
                "total": len(assessments),
                "user": sum(1 for item in assessments if item.extension.scope == "user"),
                "system": sum(1 for item in assessments if item.extension.scope == "system"),
                "compatible": sum(1 for item in assessments if item.status == "compatible"),
                "update_available": sum(
                    1 for item in assessments if item.status == "update_available"
                ),
                "incompatible": sum(1 for item in assessments if item.status == "incompatible"),
                "unknown": sum(1 for item in assessments if item.status == "unknown"),
                "guarded": sum(1 for item in assessments if item.guarded),
                "findings": len(findings),
            },
        }
        write_json(runtime.stdout, payload)
    else:
        _render_check(
            runtime,
            shell,
            pacman,
            pending,
            target,
            source,
            live,
            version_validation,
            assessments,
            findings,
        )

    return 1 if findings else 0


def _render_check(
    runtime: Runtime,
    shell: ShellVersion,
    pacman: PacmanCheck,
    pending: PackageUpdate | None,
    target: str,
    source: str,
    live: LiveState,
    version_validation: VersionValidationState,
    assessments: list[Assessment],
    findings: list[Assessment],
) -> None:
    out = runtime.stdout
    out.write(f"Running GNOME Shell: {shell.display} (family {shell.family})\n")
    if pending is not None:
        out.write(f"Pending gnome-shell upgrade: {pending_description(pending)} (pacman -Qu)\n")
    elif pacman.available and pacman.error is None:
        out.write("Pending gnome-shell upgrade: none\n")
    source_label = {"explicit": "--target", "pacman": "pacman -Qu", "running": "running shell"}[
        source
    ]
    out.write(f"Target: {target} (source: {source_label})\n")
    if version_validation.disabled is True:
        out.write(
            "Extension version validation: DISABLED "
            "(org.gnome.shell disable-extension-version-validation=true)\n"
        )
    elif version_validation.disabled is False:
        out.write("Extension version validation: enabled\n")
    else:
        out.write(
            "Extension version validation: unknown "
            f"({version_validation.detail or 'could not read dconf key'})\n"
        )
    if not live.available:
        out.write(f"Live extension state: unavailable ({live.detail})\n")
    out.write("\n")

    if not assessments:
        out.write("No extensions found in user or system XDG data directories.\n")
    else:
        rows = []
        for assessment in assessments:
            ext = assessment.extension
            rows.append(
                [
                    ext.name,
                    ext.uuid,
                    ext.scope,
                    tri_yes_no(assessment.enabled),
                    tri_yes_no(assessment.local_supports),
                    ego_cell(assessment.ego),
                    status_label(assessment.status),
                    "yes" if assessment.guarded else "-",
                ]
            )
        status_colors = {
            "compatible": "32",
            "update_available": "33",
            "incompatible": "31",
            "unknown": "35",
        }

        def colorize(row_index: int, column_index: int, _cell: str) -> str | None:
            if not runtime.color or column_index != 6:
                return None
            return status_colors.get(assessments[row_index].status)

        table = render_table(
            ["Name", "UUID", "Scope", "Enabled", "Local", "EGO", "Status", "Guard"],
            rows,
            max_widths=[34, 46, 6, 7, 5, 12, 16, 5],
            color=runtime.color,
            colorize=colorize,
        )
        out.write(table + "\n")

    counts = {
        "compatible": sum(1 for item in assessments if item.status == "compatible"),
        "update available": sum(1 for item in assessments if item.status == "update_available"),
        "incompatible": sum(1 for item in assessments if item.status == "incompatible"),
        "unknown": sum(1 for item in assessments if item.status == "unknown"),
    }
    if assessments:
        summary = (
            f"{plural(len(assessments), 'extension')}: "
            f"{counts['compatible']} compatible, {counts['update available']} update available, "
            f"{counts['incompatible']} incompatible, {counts['unknown']} unknown"
        )
        if any(item.guarded for item in assessments):
            summary += (
                f"; {plural(sum(1 for item in assessments if item.guarded), 'extension')} guarded"
            )
        out.write("\n" + summary + ".\n")

    if findings:
        action = (
            f"\nAction needed: {plural(len(findings), 'enabled user extension')} "
            f"{'is' if len(findings) == 1 else 'are'} not compatible with GNOME Shell {target}.\n"
        )
        out.write(styled(action, "1;33", runtime.color))
        out.write(f"Run: gnome-ext-guard guard --target {target} --dry-run\n")
    elif assessments:
        out.write(f"\nNo enabled user extension is known to need action for target {target}.\n")
