"""GNOME Shell, target, and package version normalization."""

from __future__ import annotations

import re

from .models import PackageUpdate, ShellVersion

_VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?$")
_RUNNING_RE = re.compile(r"(\d+(?:\.\d+)*)")
_PACKAGE_RE = re.compile(r"^(\d+)(?:\.(\d+))?")
_PACMAN_LINE_RE = re.compile(r"^(?P<name>\S+)\s+(?P<old>\S+)\s+->\s+(?P<new>\S+)")


class VersionError(ValueError):
    """A value could not be interpreted as a GNOME Shell version."""


def normalize_target(value: str) -> str:
    """Normalize a user-supplied version to the family key used by EGO.

    Examples: ``51`` -> ``51``, ``51.2`` -> ``51``, ``3.38.1`` -> ``3.38``.
    """

    text = value.strip()
    if text.lower().startswith("gnome shell "):
        text = text[len("gnome shell ") :].strip()
    match = _VERSION_RE.fullmatch(text)
    if not match:
        raise VersionError(
            f"invalid GNOME Shell version {value!r}; expected a number such as 52, 52.1, or 3.38 "
            "(example: --target 52)"
        )
    major = int(match.group(1))
    minor_text = match.group(2)
    if major == 3:
        if minor_text is None:
            raise VersionError("legacy GNOME 3 versions need a minor number, such as 3.38")
        return f"3.{int(minor_text)}"
    if major >= 40:
        return str(major)
    raise VersionError(
        f"unsupported GNOME Shell version {value!r}; expected 40 or newer, or a legacy 3.x version"
    )


def family_from_running_version(output: str) -> ShellVersion:
    """Extract the display and family version from ``gnome-shell --version`` output."""

    match = _RUNNING_RE.search(output)
    if not match:
        raise VersionError(f"could not find a version number in {output.strip()!r}")
    display = match.group(1)
    return ShellVersion(display=display, family=normalize_target(display))


def family_from_package_version(package_version: str) -> str:
    """Extract a GNOME family from a distro package version.

    Handles epochs and package releases such as ``1:51.2-1.1`` or ``52.0-1``.
    """

    text = package_version.strip()
    if ":" in text:
        epoch, rest = text.split(":", 1)
        if epoch.isdigit():
            text = rest
    if "-" in text:
        text = text.rsplit("-", 1)[0]
    match = _PACKAGE_RE.match(text)
    if not match:
        raise VersionError(
            f"cannot derive a GNOME Shell version from package version {package_version!r}"
        )
    major = match.group(1)
    minor = match.group(2)
    if major == "3":
        if minor is None:
            raise VersionError(
                f"cannot derive a legacy GNOME 3 family from package version {package_version!r}"
            )
        return f"3.{int(minor)}"
    return normalize_target(major)


def parse_pacman_updates(output: str) -> tuple[PackageUpdate, ...]:
    """Parse the stable ``name old -> new`` lines printed by ``pacman -Qu``."""

    updates: list[PackageUpdate] = []
    for line in output.splitlines():
        match = _PACMAN_LINE_RE.match(line.strip())
        if not match:
            continue
        new_version = match.group("new")
        try:
            family: str | None = family_from_package_version(new_version)
        except VersionError:
            family = None
        updates.append(
            PackageUpdate(
                name=match.group("name"),
                old_version=match.group("old"),
                new_version=new_version,
                target_family=family,
            )
        )
    return tuple(updates)
