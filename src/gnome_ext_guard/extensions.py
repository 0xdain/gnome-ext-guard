"""Discover filesystem-visible GNOME Shell extensions in XDG data directories."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from .models import LocalExtension, Scope
from .versions import VersionError, normalize_target

_UUID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@-]{0,254}$")


def home_directory(env: Mapping[str, str]) -> Path:
    """Return HOME from the supplied environment, falling back to the OS user."""

    home = env.get("HOME")
    if home and Path(home).is_absolute():
        return Path(home)
    return Path.home()


def xdg_data_home(env: Mapping[str, str]) -> Path:
    value = env.get("XDG_DATA_HOME", "")
    if value and Path(value).is_absolute():
        return Path(value)
    return home_directory(env) / ".local" / "share"


def xdg_data_dirs(env: Mapping[str, str]) -> tuple[Path, ...]:
    value = env.get("XDG_DATA_DIRS", "")
    if not value:
        return (Path("/usr/local/share"), Path("/usr/share"))
    directories = [Path(item) for item in value.split(":") if item and Path(item).is_absolute()]
    if not directories:
        return (Path("/usr/local/share"), Path("/usr/share"))
    return tuple(dict.fromkeys(directories))


def extension_roots(env: Mapping[str, str]) -> tuple[tuple[Scope, Path], ...]:
    """Return ``(scope, extensions directory)`` pairs in load-precedence order."""

    roots: list[tuple[Scope, Path]] = [("user", xdg_data_home(env) / "gnome-shell" / "extensions")]
    seen = {roots[0][1]}
    for data_dir in xdg_data_dirs(env):
        path = data_dir / "gnome-shell" / "extensions"
        if path not in seen:
            roots.append(("system", path))
            seen.add(path)
    return tuple(roots)


def _read_extension(directory: Path, scope: Scope, uuid: str) -> LocalExtension:
    metadata_path = directory / "metadata.json"
    if not _UUID_RE.fullmatch(uuid):
        return LocalExtension(
            uuid=uuid,
            name=uuid,
            version=None,
            shell_versions=(),
            path=directory,
            scope=scope,
            metadata_error="extension directory name is not a valid UUID",
        )
    try:
        raw = metadata_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return LocalExtension(
            uuid=uuid,
            name=uuid,
            version=None,
            shell_versions=(),
            path=directory,
            scope=scope,
            metadata_error=f"cannot read metadata.json: {exc}",
        )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return LocalExtension(
            uuid=uuid,
            name=uuid,
            version=None,
            shell_versions=(),
            path=directory,
            scope=scope,
            metadata_error=f"metadata.json is not valid JSON: {exc}",
        )
    if not isinstance(data, dict):
        return LocalExtension(
            uuid=uuid,
            name=uuid,
            version=None,
            shell_versions=(),
            path=directory,
            scope=scope,
            metadata_error="metadata.json does not contain a JSON object",
        )

    metadata_uuid = data.get("uuid")
    if metadata_uuid is not None and metadata_uuid != uuid:
        return LocalExtension(
            uuid=uuid,
            name=str(data.get("name") or uuid),
            version=None,
            shell_versions=(),
            path=directory,
            scope=scope,
            metadata_error=f"metadata uuid {metadata_uuid!r} does not match directory name",
        )

    raw_name = data.get("name")
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else uuid
    raw_version = data.get("version")
    version = (
        str(raw_version)
        if isinstance(raw_version, (str, int)) and not isinstance(raw_version, bool)
        else None
    )

    raw_versions = data.get("shell-version")
    shell_versions: tuple[str, ...] = ()
    if isinstance(raw_versions, list):
        shell_versions = tuple(item for item in raw_versions if isinstance(item, str))

    return LocalExtension(
        uuid=uuid,
        name=name,
        version=version,
        shell_versions=shell_versions,
        path=directory,
        scope=scope,
    )


def discover_extensions(env: Mapping[str, str] | None = None) -> list[LocalExtension]:
    """Find extensions, letting user copies shadow system copies with the same UUID."""

    resolved_env: Mapping[str, str] = os.environ if env is None else env
    found: dict[str, LocalExtension] = {}
    for scope, root in extension_roots(resolved_env):
        try:
            entries = sorted(root.iterdir(), key=lambda path: path.name)
        except OSError:
            continue
        for directory in entries:
            if directory.name.startswith(".") or not directory.is_dir():
                continue
            if directory.name in found:
                continue
            found[directory.name] = _read_extension(directory, scope, directory.name)
    return sorted(found.values(), key=lambda ext: (0 if ext.scope == "user" else 1, ext.uuid))


def local_supports(extension: LocalExtension, target_family: str) -> bool | None:
    """Whether installed metadata explicitly supports the target family.

    Returns ``None`` when metadata is unreadable or declares no valid versions;
    this is deliberately distinct from a known ``False``.
    """

    if extension.metadata_error is not None or not extension.shell_versions:
        return None
    saw_valid = False
    for declared in extension.shell_versions:
        try:
            family = normalize_target(declared)
        except VersionError:
            continue
        saw_valid = True
        if family == target_family:
            return True
    return False if saw_valid else None
