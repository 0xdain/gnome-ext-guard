"""Crash-safe local state: active guard ledger and checksummed snapshots."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .errors import StateError
from .extensions import home_directory
from .gvariant import GvariantError, parse_string_array
from .models import DconfKey, LocalExtension, ShellVersion, Snapshot
from .system import DISABLED_KEY, ENABLED_KEY, EXTENSIONS_DIR, SystemTools

_LEDGER_FILENAME = "guard-state.json"
_SNAPSHOT_ID_RE = re.compile(r"^(\d{8}T\d{6}\d{6}Z)-([0-9a-f]{6,16})$")
_ALLOWED_SNAPSHOT_FILES = frozenset(
    {"extensions.dconf", "enabled-extensions.txt", "disabled-extensions.txt"}
)
_KEY_FILE_NAMES = {
    "enabled_extensions_key": "enabled-extensions.txt",
    "disabled_extensions_key": "disabled-extensions.txt",
}


def isoformat_z(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def count_dconf_keys(dump: str) -> int:
    """Count key assignments in a ``dconf dump`` document."""

    count = 0
    for line in dump.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("[") and "=" in stripped:
            count += 1
    return count


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(payload: object) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def _key_to_manifest(key: DconfKey) -> dict[str, object]:
    return {
        "is_set": key.is_set,
        "raw": key.raw,
        "values": list(key.values) if key.values is not None else None,
    }


def _key_from_manifest(raw: object, label: str, snapshot_id: str) -> DconfKey:
    if not isinstance(raw, dict):
        raise StateError(f"snapshot {snapshot_id} has an invalid {label}")
    is_set = raw.get("is_set")
    value = raw.get("raw")
    values = raw.get("values")
    if not isinstance(is_set, bool):
        raise StateError(f"snapshot {snapshot_id} has an invalid {label}")
    if not is_set:
        if value is not None or values is not None:
            raise StateError(f"snapshot {snapshot_id} has an inconsistent unset {label}")
        return DconfKey(False, None, None)
    if not isinstance(value, str):
        raise StateError(f"snapshot {snapshot_id} has an invalid raw {label}")
    if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
        raise StateError(f"snapshot {snapshot_id} has invalid parsed {label} values")
    return DconfKey(True, value, tuple(values))


def validate_ledger(raw: object, source: str) -> dict[str, dict[str, object]]:
    """Validate and normalize the guard ledger JSON document."""

    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise StateError(f"{source} has an unsupported ledger schema")
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        raise StateError(f"{source} has no valid ledger entries")
    normalized: dict[str, dict[str, object]] = {}
    for uuid, entry in entries.items():
        if not isinstance(uuid, str) or not uuid or not isinstance(entry, dict):
            raise StateError(f"{source} contains an invalid ledger entry")
        if entry.get("uuid") not in (None, uuid):
            raise StateError(f"{source} ledger entry UUID does not match its key")
        name = entry.get("name")
        state = entry.get("state")
        snapshot_id = entry.get("snapshot_id")
        target = entry.get("target")
        since = entry.get("since")
        version = entry.get("extension_version")
        origin = entry.get("origin", "guard")
        if (
            not isinstance(name, str)
            or state not in {"disabling", "disabled"}
            or not isinstance(snapshot_id, str)
            or not isinstance(target, str)
            or not isinstance(since, str)
            or (version is not None and not isinstance(version, str))
            or origin not in {"guard", "restore"}
        ):
            raise StateError(f"{source} contains an invalid ledger entry for {uuid}")
        normalized[uuid] = {
            "uuid": uuid,
            "name": name,
            "state": state,
            "snapshot_id": snapshot_id,
            "target": target,
            "since": since,
            "extension_version": version,
            "origin": origin,
        }
    return normalized


class StateStore:
    """Owns ``~/.local/state/gnome-ext-guard`` and all writes beneath it."""

    def __init__(
        self,
        root: Path,
        *,
        now: Callable[[], datetime] | None = None,
        token: Callable[[int], str] | None = None,
    ) -> None:
        self.root = Path(root)
        self.snapshots_dir = self.root / "snapshots"
        self.ledger_path = self.root / _LEDGER_FILENAME
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._token = token or secrets.token_hex

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> StateStore:
        value = env.get("XDG_STATE_HOME", "")
        if value and Path(value).is_absolute():
            base = Path(value)
        else:
            base = home_directory(env) / ".local" / "state"
        return cls(base / "gnome-ext-guard")

    def _ensure_directory(self, path: Path) -> None:
        if path.is_symlink():
            raise StateError(f"refusing to use symlinked state directory: {path}")
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.is_dir():
                raise StateError(f"state path is not a directory: {path}")
            path.chmod(0o700)
        except StateError:
            raise
        except OSError as exc:
            raise StateError(f"cannot create state directory {path}: {exc}") from exc

    def _ensure_root(self) -> None:
        self._ensure_directory(self.root)

    def _ensure_snapshots(self) -> None:
        self._ensure_root()
        self._ensure_directory(self.snapshots_dir)

    def _atomic_write(self, path: Path, data: bytes) -> None:
        temporary: str | None = None
        fd: int | None = None
        try:
            fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                fd = None
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            temporary = None
            self._fsync_directory(path.parent)
        except OSError as exc:
            raise StateError(f"cannot write {path}: {exc}") from exc
        finally:
            if fd is not None:
                with suppress(OSError):
                    os.close(fd)
            if temporary is not None:
                with suppress(OSError):
                    os.unlink(temporary)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    @contextmanager
    def lock(self):
        """Hold a non-blocking exclusive lock for a mutating operation."""

        self._ensure_root()
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.root / ".lock", flags, 0o600)
        except OSError as exc:
            raise StateError(f"cannot open state lock: {exc}") from exc
        try:
            try:
                os.fchmod(fd, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StateError("another gnome-ext-guard operation is already running") from exc
            except OSError as exc:
                raise StateError(f"cannot lock guard state: {exc}") from exc
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def load_ledger(self) -> dict[str, dict[str, object]]:
        if not self.ledger_path.exists():
            return {}
        if self.ledger_path.is_symlink():
            raise StateError(f"refusing to read symlinked ledger: {self.ledger_path}")
        try:
            raw = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise StateError(f"cannot read guard ledger {self.ledger_path}: {exc}") from exc
        return validate_ledger(raw, str(self.ledger_path))

    def save_ledger(self, entries: Mapping[str, Mapping[str, object]]) -> None:
        self._ensure_root()
        normalized = validate_ledger(
            {"schema_version": 1, "entries": {key: dict(value) for key, value in entries.items()}},
            "guard ledger",
        )
        payload = {"schema_version": 1, "entries": normalized}
        self._atomic_write(self.ledger_path, _json_bytes(payload))

    def _backup_key(self, tools: SystemTools, path: str, label: str) -> DconfKey:
        result, is_set, raw = tools.dconf_read(path)
        if not result.ok:
            raise StateError(f"cannot back up {label}: {result.describe_failure()}")
        if not is_set:
            return DconfKey(False, None, None)
        try:
            values = parse_string_array(raw)
        except GvariantError as exc:
            raise StateError(f"cannot back up {label}: {exc}") from exc
        return DconfKey(True, raw, values)

    def _new_snapshot_id(self) -> tuple[str, datetime, str]:
        for _ in range(16):
            created = self.now()
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            stamp = created.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            snapshot_id = f"{stamp}-{self._token(4)}"
            if not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
                raise StateError("internal error: generated an invalid snapshot identifier")
            if not (self.snapshots_dir / snapshot_id).exists():
                return snapshot_id, created, isoformat_z(created)
        raise StateError("could not allocate a unique snapshot identifier")

    @staticmethod
    def _write_snapshot_file(directory: Path, name: str, data: bytes) -> str:
        path = directory / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            if fd >= 0:
                with suppress(OSError):
                    os.close(fd)
            raise
        return _sha256(data)

    def create_snapshot(
        self,
        *,
        kind: str,
        running: ShellVersion,
        target_family: str | None,
        tools: SystemTools,
        ledger: Mapping[str, Mapping[str, object]],
        observed_enabled: Iterable[str] | None = None,
        extensions: Iterable[LocalExtension] = (),
    ) -> Snapshot:
        """Capture dconf, extension lists, audit details, and the ledger atomically."""

        self._ensure_snapshots()
        dump_result = tools.dconf_dump(EXTENSIONS_DIR)
        if not dump_result.ok:
            raise StateError(
                f"cannot back up dconf extension settings: {dump_result.describe_failure()}"
            )
        dump = dump_result.stdout or ""
        enabled_key = self._backup_key(tools, ENABLED_KEY, "enabled-extensions")
        disabled_key = self._backup_key(tools, DISABLED_KEY, "disabled-extensions")
        normalized_ledger = validate_ledger(
            {"schema_version": 1, "entries": {key: dict(value) for key, value in ledger.items()}},
            "guard ledger",
        )
        snapshot_id, _created, created_at = self._new_snapshot_id()
        final_dir = self.snapshots_dir / snapshot_id
        staging: Path | None = Path(
            tempfile.mkdtemp(prefix=f".tmp-{snapshot_id}-", dir=self.snapshots_dir)
        )
        try:
            checksums: dict[str, str] = {}
            checksums["extensions.dconf"] = self._write_snapshot_file(
                staging, "extensions.dconf", dump.encode("utf-8")
            )
            for label, key in (
                ("enabled_extensions_key", enabled_key),
                ("disabled_extensions_key", disabled_key),
            ):
                if key.is_set and key.raw is not None:
                    filename = _KEY_FILE_NAMES[label]
                    checksums[filename] = self._write_snapshot_file(
                        staging, filename, key.raw.encode("utf-8")
                    )

            audit = [
                {
                    "uuid": ext.uuid,
                    "name": ext.name,
                    "source": ext.scope,
                    "version": ext.version,
                    "shell_versions": list(ext.shell_versions),
                }
                for ext in extensions
            ]
            manifest: dict[str, Any] = {
                "schema_version": 1,
                "id": snapshot_id,
                "kind": kind,
                "created_at": created_at,
                "tool_version": __version__,
                "running_version": running.display,
                "running_family": running.family,
                "target_family": target_family,
                "observed_enabled": sorted(observed_enabled)
                if observed_enabled is not None
                else None,
                "extensions": audit,
                "enabled_extensions_key": _key_to_manifest(enabled_key),
                "disabled_extensions_key": _key_to_manifest(disabled_key),
                "guard_ledger": normalized_ledger,
                "files": checksums,
            }
            self._write_snapshot_file(staging, "manifest.json", _json_bytes(manifest))
            self._fsync_directory(staging)
            os.rename(staging, final_dir)
            staging = None
            self._fsync_directory(self.snapshots_dir)
        except StateError:
            raise
        except OSError as exc:
            raise StateError(f"cannot write snapshot {snapshot_id}: {exc}") from exc
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
        return self.load_snapshot(snapshot_id)

    def _snapshot_dir(self, snapshot_id: str) -> Path:
        if not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
            raise StateError(f"invalid snapshot id {snapshot_id!r}")
        if self.root.is_symlink() or self.snapshots_dir.is_symlink():
            raise StateError("refusing to use a symlinked state or snapshots directory")
        return self.snapshots_dir / snapshot_id

    def load_snapshot(self, snapshot_id: str) -> Snapshot:
        """Load a snapshot after validating its manifest and file checksums."""

        directory = self._snapshot_dir(snapshot_id)
        if directory.is_symlink() or not directory.is_dir():
            raise StateError(f"snapshot {snapshot_id!r} does not exist")
        manifest_path = directory / "manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise StateError(f"snapshot {snapshot_id} has no regular manifest.json")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise StateError(f"cannot read snapshot {snapshot_id}: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
            raise StateError(f"snapshot {snapshot_id} uses an unsupported manifest schema")
        if manifest.get("id") != snapshot_id:
            raise StateError(f"snapshot {snapshot_id} has a mismatched identifier")
        kind = manifest.get("kind")
        created_at = manifest.get("created_at")
        running_version = manifest.get("running_version")
        running_family = manifest.get("running_family")
        target_family = manifest.get("target_family")
        if (
            not isinstance(kind, str)
            or not kind
            or not isinstance(created_at, str)
            or not isinstance(running_version, str)
            or not isinstance(running_family, str)
            or (target_family is not None and not isinstance(target_family, str))
        ):
            raise StateError(f"snapshot {snapshot_id} has invalid metadata")

        enabled_key = _key_from_manifest(
            manifest.get("enabled_extensions_key"), "enabled-extensions record", snapshot_id
        )
        disabled_key = _key_from_manifest(
            manifest.get("disabled_extensions_key"), "disabled-extensions record", snapshot_id
        )
        files = manifest.get("files")
        if not isinstance(files, dict) or any(
            not isinstance(name, str) or not isinstance(digest, str)
            for name, digest in files.items()
        ):
            raise StateError(f"snapshot {snapshot_id} has an invalid checksum list")
        expected_files = {"extensions.dconf"}
        if enabled_key.is_set:
            expected_files.add("enabled-extensions.txt")
        if disabled_key.is_set:
            expected_files.add("disabled-extensions.txt")
        if set(files) != expected_files or not set(files) <= _ALLOWED_SNAPSHOT_FILES:
            raise StateError(f"snapshot {snapshot_id} has an inconsistent file list")

        contents: dict[str, bytes] = {}
        for name in sorted(expected_files):
            path = directory / name
            if path.is_symlink():
                raise StateError(f"snapshot {snapshot_id} contains a symlinked file: {name}")
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise StateError(f"snapshot {snapshot_id} is missing {name}: {exc}") from exc
            if not hmac.compare_digest(_sha256(data), files[name]):
                raise StateError(f"snapshot {snapshot_id} is corrupt: checksum mismatch for {name}")
            contents[name] = data
        try:
            dump = contents["extensions.dconf"].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StateError(f"snapshot {snapshot_id} has a non-UTF-8 settings dump") from exc

        ledger = validate_ledger(
            {"schema_version": 1, "entries": manifest.get("guard_ledger")},
            f"snapshot {snapshot_id}",
        )
        return Snapshot(
            id=snapshot_id,
            kind=kind,
            created_at=created_at,
            running_version=running_version,
            running_family=running_family,
            target_family=target_family,
            dump=dump,
            enabled_key=enabled_key,
            disabled_key=disabled_key,
            ledger=ledger,
            manifest=manifest,
        )

    def list_snapshot_ids(self) -> list[str]:
        if not self.snapshots_dir.exists():
            return []
        if self.snapshots_dir.is_symlink() or not self.snapshots_dir.is_dir():
            raise StateError(f"invalid snapshots directory: {self.snapshots_dir}")
        try:
            names = [
                entry.name
                for entry in self.snapshots_dir.iterdir()
                if _SNAPSHOT_ID_RE.fullmatch(entry.name) and entry.is_dir()
            ]
        except OSError as exc:
            raise StateError(f"cannot list snapshots: {exc}") from exc
        return sorted(names)

    def latest_snapshot_id(self) -> str:
        ids = self.list_snapshot_ids()
        if not ids:
            raise StateError("no snapshots found; run 'gnome-ext-guard guard' first")
        return ids[-1]

    def load_latest_snapshot(self) -> Snapshot:
        return self.load_snapshot(self.latest_snapshot_id())
