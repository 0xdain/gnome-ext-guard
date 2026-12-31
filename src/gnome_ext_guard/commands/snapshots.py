"""Implementation of the read-only ``gnome-ext-guard snapshots`` command."""

from __future__ import annotations

from dataclasses import dataclass

from ..models import Snapshot
from ..render import plural, render_table, write_json
from ..runtime import Runtime


@dataclass(frozen=True)
class SnapshotsOptions:
    json_output: bool = False


@dataclass(frozen=True)
class SnapshotSummary:
    id: str
    created_at: str
    kind: str
    running_version: str
    target_family: str | None
    enabled: int
    guarded: int


def _enabled_count(snapshot: Snapshot) -> int:
    observed = snapshot.manifest.get("observed_enabled")
    if isinstance(observed, list):
        return len(observed)
    if snapshot.enabled_key.values is not None:
        return len(snapshot.enabled_key.values)
    return 0


def collect_snapshots(runtime: Runtime) -> list[SnapshotSummary]:
    """Load and verify snapshots, newest first."""

    summaries: list[SnapshotSummary] = []
    for snapshot_id in reversed(runtime.store.list_snapshot_ids()):
        snapshot = runtime.store.load_snapshot(snapshot_id)
        summaries.append(
            SnapshotSummary(
                id=snapshot.id,
                created_at=snapshot.created_at,
                kind=snapshot.kind,
                running_version=snapshot.running_version,
                target_family=snapshot.target_family,
                enabled=_enabled_count(snapshot),
                guarded=len(snapshot.ledger),
            )
        )
    return summaries


def _payload(summary: SnapshotSummary) -> dict[str, object]:
    return {
        "id": summary.id,
        "created_at": summary.created_at,
        "kind": summary.kind,
        "running_version": summary.running_version,
        "target_family": summary.target_family,
        "enabled": summary.enabled,
        "guarded": summary.guarded,
    }


def _display_time(created_at: str) -> str:
    if created_at.endswith("Z") and "T" in created_at:
        return created_at[:-1].replace("T", " ") + " UTC"
    return created_at


def run_snapshots(runtime: Runtime, options: SnapshotsOptions) -> int:
    summaries = collect_snapshots(runtime)
    if options.json_output:
        write_json(
            runtime.stdout,
            {
                "schema_version": 1,
                "snapshots": [_payload(summary) for summary in summaries],
            },
        )
        return 0

    out = runtime.stdout
    if not summaries:
        out.write("No snapshots saved yet.\n")
        out.write("Preview a backup with: gnome-ext-guard guard --dry-run\n")
        out.write("Save one before an upgrade with: gnome-ext-guard guard\n")
        return 0

    rows = [
        [
            summary.id,
            summary.kind,
            summary.running_version,
            str(summary.enabled),
            str(summary.guarded),
            _display_time(summary.created_at),
        ]
        for summary in summaries
    ]
    out.write(f"Saved snapshots ({plural(len(summaries), 'snapshot')}, newest first):\n\n")
    out.write(
        render_table(
            ["Snapshot ID", "Kind", "Shell", "Enabled", "Guarded", "Created (UTC)"],
            rows,
            max_widths=[36, 12, 8, 7, 7, 23],
            color=runtime.color,
        )
        + "\n"
    )
    out.write("\nRestore one with: gnome-ext-guard restore <snapshot-id>\n")
    out.write("Preview first with: gnome-ext-guard restore <snapshot-id> --dry-run\n")
    return 0
