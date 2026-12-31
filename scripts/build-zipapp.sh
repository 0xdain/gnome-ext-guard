#!/usr/bin/env bash
# Build a reproducible, stdlib-only, single-file executable zipapp.
# Usage: scripts/build-zipapp.sh [output-path]   (default: dist/gnome-ext-guard)
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUTPUT="${1:-$ROOT/dist/gnome-ext-guard}"
PYTHON="${PYTHON:-python3}"
TMP_OUTPUT="${OUTPUT}.tmp.$$"

mkdir -p "$(dirname -- "$OUTPUT")"
trap 'rm -f -- "$TMP_OUTPUT"' EXIT

"$PYTHON" - "$ROOT/src/gnome_ext_guard" "$TMP_OUTPUT" <<'PY'
"""Write a deterministic executable zipapp with fixed metadata and sorted entries."""

import pathlib
import stat
import sys
import zipfile

source = pathlib.Path(sys.argv[1])
target = pathlib.Path(sys.argv[2])

files: list[tuple[str, pathlib.Path]] = []
for path in sorted(source.rglob("*")):
    if not path.is_file():
        continue
    if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
        continue
    archive_name = f"{source.name}/{path.relative_to(source).as_posix()}"
    files.append((archive_name, path))
files.sort(key=lambda item: item[0])
if not files:
    raise SystemExit(f"no Python package files found under {source}")


def entry(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # Unix
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    return info


main_py = (
    "from gnome_ext_guard.cli import entrypoint\n\n"
    'if __name__ == "__main__":\n'
    "    entrypoint()\n"
).encode("utf-8")

with target.open("wb") as raw:
    raw.write(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(raw, "w") as archive:
        for archive_name, path in files:
            archive.writestr(entry(archive_name), path.read_bytes())
        archive.writestr(entry("__main__.py"), main_py)
PY

chmod 755 "$TMP_OUTPUT"
mv -f -- "$TMP_OUTPUT" "$OUTPUT"

VERSION_OUTPUT="$("$OUTPUT" --version)"
HELP_OUTPUT="$("$OUTPUT" --help)"
case "$VERSION_OUTPUT" in
    "gnome-ext-guard "*) ;;
    *)
        printf 'zipapp --version returned unexpected output: %s\n' "$VERSION_OUTPUT" >&2
        exit 1
        ;;
esac
case "$HELP_OUTPUT" in
    *"COMMAND"*) ;;
    *)
        printf 'zipapp --help did not show command help\n' >&2
        exit 1
        ;;
esac

printf 'Built %s\n' "$OUTPUT"
printf '%s\n' "$VERSION_OUTPUT"
printf 'Verified --version and --help\n'
