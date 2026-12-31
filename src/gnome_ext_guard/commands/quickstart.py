"""Friendly zero-argument quick-start summary."""

from __future__ import annotations

from .. import __version__
from ..errors import PreflightError
from ..extensions import discover_extensions
from ..render import plural, styled
from ..runtime import Runtime


def run_quickstart(runtime: Runtime) -> int:
    """Show running environment and the main workflow without changing anything."""

    out = runtime.stdout
    color = runtime.color
    out.write(styled(f"gnome-ext-guard {__version__}", "1", color) + "\n")
    out.write("Keep your GNOME Shell extensions safe across desktop upgrades.\n\n")

    try:
        shell = runtime.tools.running_shell()
        out.write(f"GNOME Shell {shell.display} (family {shell.family})\n")
    except PreflightError:
        out.write("GNOME Shell: not detected\n")

    extensions = discover_extensions(runtime.env)
    live = runtime.tools.live_state()
    installed = plural(len(extensions), "extension")
    if live.available:
        enabled = sum(1 for ext in extensions if ext.uuid in live.enabled)
        out.write(f"{installed} installed, {enabled} enabled\n")
    else:
        out.write(f"{installed} installed\n")

    out.write("\nThree commands cover an upgrade:\n\n")
    commands = [
        ("check", "see what works before you upgrade"),
        ("guard --dry-run", "preview which extensions would be paused"),
        ("sync", "re-enable guarded extensions when they are ready"),
    ]
    for command, description in commands:
        label = styled(f"gnome-ext-guard {command}".ljust(34), "36", color)
        out.write(f"  {label}  {description}\n")

    out.write("\nAlso:\n")
    extras = [
        ("snapshots", "list saved backups"),
        ("restore --dry-run", "preview restoring a backup"),
    ]
    for command, description in extras:
        label = styled(f"gnome-ext-guard {command}".ljust(34), "36", color)
        out.write(f"  {label}  {description}\n")

    out.write("\nRun 'gnome-ext-guard <command> --help' for options.\n")
    return 0
