"""Command-line entry point for gnome-ext-guard."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from . import __version__
from .commands.check import CheckOptions, run_check
from .commands.guard import GuardOptions, run_guard
from .commands.restore import RestoreOptions, run_restore
from .commands.sync import SyncOptions, run_sync
from .errors import GuardError
from .runtime import Runtime


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gnome-ext-guard",
        description=(
            "Check, back up, and safely disable incompatible GNOME Shell extensions "
            "before a desktop upgrade, then re-enable them when they are ready."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    check = subparsers.add_parser(
        "check",
        help="inspect extensions and report compatibility with a target GNOME version",
        description=(
            "Inspect user and system extensions. The target defaults to a pending "
            "gnome-shell package update when pacman can detect one, otherwise to the "
            "running GNOME Shell family."
        ),
    )
    check.add_argument(
        "--target",
        metavar="VERSION",
        help="target GNOME Shell version, e.g. 52, 52.1, or 3.38 (default: pending/running)",
    )
    check.add_argument("--json", action="store_true", help="emit machine-readable JSON only")

    guard = subparsers.add_parser(
        "guard",
        help="back up extension state and disable incompatible enabled user extensions",
        description=(
            "Save a checksummed snapshot of extension dconf settings and enabled/disabled "
            "lists, then disable enabled user extensions whose installed metadata does not "
            "support the target. System extensions and disabled extensions are untouched. "
            "The target defaults to a pending pacman gnome-shell update; --target is required "
            "when no pending update is detected."
        ),
    )
    guard.add_argument("--target", metavar="VERSION", help="GNOME version to guard against")
    guard.add_argument(
        "--dry-run", action="store_true", help="show actions without changing anything"
    )

    sync = subparsers.add_parser(
        "sync",
        help="re-enable guarded extensions once installed metadata supports the running Shell",
        description=(
            "Reconsider only extensions disabled by gnome-ext-guard. Installed metadata is "
            "authoritative for re-enabling; extensions.gnome.org is queried only to explain "
            "whether an update is available for extensions that must stay disabled."
        ),
    )
    sync.add_argument(
        "--dry-run", action="store_true", help="show actions without changing anything"
    )

    restore = subparsers.add_parser(
        "restore",
        help="restore extension settings and lists from a snapshot",
        description=(
            "Restore a snapshot (latest by default): extension settings, enabled/disabled "
            "lists, and the guard ledger. An automatic pre-restore snapshot is saved first. "
            "User extensions known to be incompatible with the running Shell are withheld "
            "from the restored enabled list and remain guarded for a later sync."
        ),
    )
    restore.add_argument(
        "snapshot",
        nargs="?",
        metavar="SNAPSHOT",
        help="snapshot directory name under the state directory (default: latest)",
    )
    restore.add_argument(
        "--dry-run", action="store_true", help="show actions without changing anything"
    )
    return parser


def main(argv: Sequence[str] | None = None, *, runtime: Runtime | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    active = runtime if runtime is not None else Runtime.create()
    try:
        if args.command == "check":
            return run_check(active, CheckOptions(target=args.target, json_output=args.json))
        if args.command == "guard":
            return run_guard(active, GuardOptions(target=args.target, dry_run=args.dry_run))
        if args.command == "sync":
            return run_sync(active, SyncOptions(dry_run=args.dry_run))
        if args.command == "restore":
            return run_restore(active, RestoreOptions(snapshot=args.snapshot, dry_run=args.dry_run))
        parser.error(f"unknown command {args.command!r}")
    except GuardError as exc:
        active.stderr.write(f"gnome-ext-guard: error: {exc}\n")
        return exc.exit_code
    except KeyboardInterrupt:
        active.stderr.write("\nInterrupted.\n")
        return 130
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except OSError:
            pass
        return 0
    return 2


def entrypoint() -> None:
    raise SystemExit(main())
