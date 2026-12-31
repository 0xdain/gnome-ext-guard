"""Command-line entry point for gnome-ext-guard."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from . import __version__
from .commands.check import CheckOptions, run_check
from .commands.guard import GuardOptions, run_guard
from .commands.quickstart import run_quickstart
from .commands.restore import RestoreOptions, run_restore
from .commands.snapshots import SnapshotsOptions, run_snapshots
from .commands.sync import SyncOptions, run_sync
from .errors import GuardError
from .runtime import Runtime


class FriendlyParser(argparse.ArgumentParser):
    """Plain error messages that always point to the next useful command."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\nTry '{self.prog} --help' for usage.\n")


def build_parser() -> argparse.ArgumentParser:
    parser = FriendlyParser(
        prog="gnome-ext-guard",
        description="Keep GNOME Shell extensions safe across desktop upgrades.",
        epilog=(
            "Run 'gnome-ext-guard' with no arguments for a quick start, or "
            "'gnome-ext-guard <command> --help' for command options."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(
        dest="command", required=False, metavar="COMMAND", parser_class=FriendlyParser
    )

    check = subparsers.add_parser(
        "check",
        help="see what works before you upgrade",
        description=(
            "Check installed extensions against a GNOME version. The target defaults to a "
            "pending gnome-shell package update when available, otherwise the running Shell."
        ),
    )
    check.add_argument(
        "--target",
        metavar="VERSION",
        help="GNOME version to check, e.g. 52 or 52.1 (default: pending/running)",
    )
    check.add_argument("--json", action="store_true", help="emit machine-readable JSON only")

    guard = subparsers.add_parser(
        "guard",
        help="back up settings and pause incompatible enabled user extensions",
        description=(
            "Save a checksummed backup of extension settings and enabled/disabled lists, then "
            "disable enabled user extensions that do not support the target. System extensions "
            "and already-disabled extensions are left alone."
        ),
    )
    guard.add_argument(
        "--target",
        metavar="VERSION",
        help="GNOME version to guard against, e.g. 52 (default: pending pacman update)",
    )
    guard.add_argument(
        "--dry-run", action="store_true", help="show what would happen without changing anything"
    )

    sync = subparsers.add_parser(
        "sync",
        help="re-enable guarded extensions when they support the running Shell",
        description=(
            "Reconsider only extensions disabled by gnome-ext-guard. Installed metadata decides "
            "when it is safe to re-enable; extensions.gnome.org is used only for update hints."
        ),
    )
    sync.add_argument(
        "--dry-run", action="store_true", help="show what would happen without changing anything"
    )

    snapshots = subparsers.add_parser(
        "snapshots",
        help="list saved snapshots (backups)",
        description="List saved snapshots newest first. This command is read-only.",
    )
    snapshots.add_argument("--json", action="store_true", help="emit machine-readable JSON only")

    restore = subparsers.add_parser(
        "restore",
        help="restore extension settings and lists from a snapshot",
        description=(
            "Restore a snapshot (latest by default): extension settings, enabled/disabled lists, "
            "and the guard ledger. A pre-restore backup is saved automatically, and currently "
            "incompatible user extensions are withheld safely."
        ),
    )
    restore.add_argument(
        "snapshot",
        nargs="?",
        metavar="SNAPSHOT",
        help="snapshot ID from 'gnome-ext-guard snapshots' (default: latest)",
    )
    restore.add_argument(
        "--dry-run", action="store_true", help="show what would happen without changing anything"
    )
    return parser


def main(argv: Sequence[str] | None = None, *, runtime: Runtime | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    active = runtime if runtime is not None else Runtime.create()
    try:
        if args.command is None:
            return run_quickstart(active)
        if args.command == "check":
            return run_check(active, CheckOptions(target=args.target, json_output=args.json))
        if args.command == "guard":
            return run_guard(active, GuardOptions(target=args.target, dry_run=args.dry_run))
        if args.command == "sync":
            return run_sync(active, SyncOptions(dry_run=args.dry_run))
        if args.command == "snapshots":
            return run_snapshots(active, SnapshotsOptions(json_output=args.json))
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
