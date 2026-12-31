# Advanced guide

Deep dive into compatibility rules, safety guarantees, snapshots, machine-readable
output, packaging, and the optional pacman hook. For installation and everyday
commands, start with the [README](../README.md).

## How compatibility is decided

The installed `metadata.json` `shell-version` list is authoritative: it is what
GNOME Shell validates when loading an extension. `extensions.gnome.org` (EGO) is
advisory and tells you whether a compatible release exists.

| Installed metadata supports target | EGO supports target | Status | `guard` action |
| --- | --- | --- | --- |
| yes | either | compatible | none |
| no | yes | update available | disable if enabled user extension |
| no | no / unlisted / API error | incompatible | disable if enabled user extension |
| unreadable or no usable versions | any | unknown | none; reported and left untouched |

`guard` and `sync` safety decisions work offline. EGO is queried by `check`, and
by `sync` only to explain whether an update is available for extensions that must
stay guarded. EGO compatibility is read only from `shell_version_map[<family>]`;
top-level version fields are ignored because they can fall back to the newest
release for an unsupported Shell.

Target versions accept `52`, `52.1` (family `52`), and legacy `3.38` (family
`3.38`). Without `--target`, `check` and `guard` use a pending `gnome-shell`
package update detected by `pacman -Qu` when available; `check` falls back to the
running Shell, while `guard` asks for `--target` instead of guessing against the
already-running version.

### Version validation bypass warning

`check` reads `/org/gnome/shell/disable-extension-version-validation` through the
same injectable system adapter as all other desktop tools. An unset key means
validation is enabled (the GNOME default). If `true`, human output shows a
non-fatal warning and JSON reports:

```json
"version_validation": {"disabled": true, "detail": null}
```

If dconf cannot be read or returns an unexpected value, `disabled` is `null` and
`detail` explains why; the rest of `check` still runs. Guarding still uses
installed metadata even when GNOME's own validation is bypassed.

## Commands

### `check [--target VERSION] [--json]`

Reports name, UUID, user/system scope, live enabled state, local target support,
EGO release for the target, status, and guard state. System extensions are shown
but never modified. Missing/failing pacman, dconf, or EGO is never fatal.

### `guard [--target VERSION] [--dry-run]`

A real run takes an exclusive lock, creates a complete checksummed snapshot, and
only then disables each candidate with `gnome-extensions disable`. It never
touches system extensions, already-disabled extensions, unknown-metadata
extensions, or the user's own disabled list. A crash-safe ledger entry is written
before each disable and finalized after verification.

### `sync [--dry-run]`

Reconsiders **only** ledger entries created by `guard` or restore's safety filter:

- installed metadata now supports the running family → enable and verify;
- verified enabled → release the ledger entry;
- enable command succeeded but verification failed → roll it back with `disable`
  and keep it guarded;
- no longer installed, or already enabled by the user → release the entry;
- still incompatible → keep guarded and report EGO update availability when known.

A crash after enabling but before saving the ledger is safe: the next `sync`
observes the enabled state and releases the entry.

### `snapshots [--json]`

Read-only listing of saved snapshots, newest first. Human columns show snapshot
ID, kind, recorded Shell version, enabled count, guarded count, and creation time
(UTC). `enabled` is the number of extensions observed enabled when the snapshot
was taken (falling back to the recorded enabled list); `guarded` is the number of
entries in the guard ledger stored in that snapshot.

JSON shape (`schema_version: 1`):

```json
{
  "schema_version": 1,
  "snapshots": [
    {
      "id": "20261231T143115318170Z-2c1cc03c",
      "created_at": "2026-12-31T14:31:15Z",
      "kind": "guard",
      "running_version": "51.2",
      "target_family": "52",
      "enabled": 5,
      "guarded": 0
    }
  ]
}
```

Corrupt snapshots fail with a state error rather than being silently listed. The
command writes nothing and does not require a GNOME session.

### `restore [SNAPSHOT] [--dry-run]`

Defaults to the latest snapshot. Snapshots are validated (manifest schema,
allowed files, SHA-256 checksums, regular non-symlink files) before anything
changes. A real restore first saves an automatic `pre-restore` snapshot of current
state and ledger, then resets and reloads `/org/gnome/shell/extensions/`, restores
the enabled/disabled lists (or leaves them unset if they were unset), and restores
the snapshot's ledger. If any step fails, it attempts to roll back the settings,
lists, and ledger from the automatic snapshot and reports both snapshot IDs on
failure.

**Safety filter:** a user extension present in the restored enabled list whose
installed metadata does not support the running Shell is withheld, added to the
disabled list, and tracked as `origin: restore` in the ledger. After updating the
extension, `sync` can enable it. System entries are not filtered.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success; `check` found no known-incompatible enabled user extension |
| `1` | Findings or partial action failure (failed disable/enable, check findings, restore failure after changes began) |
| `2` | Usage error, missing target/session/tool, invalid snapshot, lock contention, or preflight/state error |
| `130` | Interrupted |

`check` treats an unavailable live enabled state conservatively: a user extension
that is not known to be disabled is still reported as a finding.

## Safety model

- **Backup before mutation:** `guard` snapshots dconf settings, enabled/disabled
  lists, metadata audit, and ledger before issuing any disable command.
- **User extensions only:** system extensions are inspected and displayed, never
  disabled or filtered by restore.
- **Dry-run is read-only:** no snapshots, ledger writes, dconf writes, or
  extension enable/disable commands are issued.
- **Atomic state:** `0700` directories, `0600` files, non-blocking lock, atomic
  JSON writes, staged snapshot directories, and SHA-256 verification on restore.
- **Crash-safe ledger:** disable/enable intent is recorded so the next `sync`
  reconciles from actual Shell state instead of trusting a half-finished write.
- **Verify and roll back:** failed sync enables are disabled again; failed
  restores attempt automatic rollback from the pre-restore snapshot.

## State and backup format

Default root: `$XDG_STATE_HOME/gnome-ext-guard` or
`~/.local/state/gnome-ext-guard`.

```text
guard-state.json               # active extensions disabled by the tool
.lock                          # non-blocking exclusive lock for mutating commands
snapshots/<id>/
  manifest.json                # metadata, parsed lists, audit, checksums, ledger
  extensions.dconf             # exact dconf dump of /org/gnome/shell/extensions/
  enabled-extensions.txt       # raw value when set
  disabled-extensions.txt      # raw value when set
```

State directories are symlink-checked and mode `0700`; files are `0600`. Snapshots
are staged and renamed atomically. Snapshot IDs are UTC microsecond timestamps plus
random hex, so lexicographic order is chronological even for back-to-back
snapshots.

## JSON output schema

`check --json` writes only JSON to stdout (diagnostics go to stderr). JSON includes
`schema_version: 1`, running/pending/target information, live-state availability,
`version_validation`, extension rows with local/EGO details, and summary counts.
The versioned schema is [`check-output.schema.json`](check-output.schema.json) and
is exercised by the test suite.

## Distribution and releases

- **Python package:** `python -m build` produces the sdist and wheel. The wheel
  contains only the `gnome_ext_guard` package and distribution metadata — never
  `contrib/`, `docs/`, `tests/`, hooks, or `PKGBUILD`.
- **Standalone zipapp:** `scripts/build-zipapp.sh` builds a reproducible,
  stdlib-only single-file executable at `dist/gnome-ext-guard` with a
  `#!/usr/bin/env python3` shebang. It verifies `--version` and `--help`; mark it
  executable after downloading from Releases (`chmod +x gnome-ext-guard`).
- **Release workflow:** `.github/workflows/release.yml` runs on `v*` tags, runs
  the tests, builds the sdist, wheel, and zipapp, generates `SHA256SUMS`, and
  publishes all four assets to the GitHub Release with `contents: write`.
- **Arch/AUR:** [`contrib/PKGBUILD`](../contrib/PKGBUILD) is a manually maintained
  template (`TODO` for the final tag/SHA-256) using `python-build`,
  `python-installer`, `python-wheel`, `python-setuptools`, and a `check()` test
  run. It installs only the wheel, README, license, and JSON schema. No AUR
  package is published yet.

## Optional pacman hook (example only)

`contrib/gnome-ext-guard.hook` and `contrib/gnome-ext-guard-pacman` are inert
examples. **Nothing in this project installs or enables them**, and the Python
wheel does not contain `contrib/`.

Pacman hooks run as root, while this tool must use the logged-in user's session
DBus, dconf, state directory, and Shell. The wrapper:

- uses compiled-in configuration and a fixed `PATH`, ignoring environment
  overrides (`GUARD_USER`, `GUARD_TARGET`, `GUARD_BIN`);
- resolves the non-root user via `getent`, refuses UID 0, and drops privileges
  with `runuser` and a clean `env -i` environment;
- refuses a `GUARD_BIN` that is not root-owned or is group/world-writable,
  printing a warning to stderr (visible in pacman's hook output/log);
- passes an explicit target, redirects guard output, bounds execution to 20s plus
  a 5s kill grace using `timeout`, and guarantees `exit 0` via traps and a final
  statement, so it fails open and never aborts an upgrade;
- skips silently when the configured user has no live session bus.

Manual setup:

1. Review and edit `GUARD_USER` and `GUARD_TARGET` in
   `contrib/gnome-ext-guard-pacman`.
2. Install the wrapper as `root:root`, mode `0755`, at
   `/usr/local/libexec/gnome-ext-guard-pacman`.
3. Install the CLI system-wide so its binary is root-owned and not
   group/world-writable (the wrapper refuses user-owned binaries).
4. Install `contrib/gnome-ext-guard.hook` as `root:root`, mode `0644`, at
   `/etc/pacman.d/hooks/gnome-ext-guard.hook`.
5. Test with `gnome-ext-guard check` and `guard --dry-run` first.

Residual risk: this is an example, not a sandbox. Root can modify the wrapper and
hook; keep both root-owned. The hook runs the configured user's own CLI as that
user, and pre-transaction hooks are synchronous, so a healthy session can delay
the upgrade by up to roughly 25 seconds. The target version must be reviewed
manually for every major GNOME upgrade because `pacman -Qu` is not reliable while
pacman holds its transaction lock.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
ruff check src tests
ruff format --check src tests
bash -n contrib/gnome-ext-guard-pacman
sh -n contrib/gnome-ext-guard-pacman
bash -n contrib/PKGBUILD
bash -n scripts/build-zipapp.sh
python3 -m json.tool docs/check-output.schema.json >/dev/null
scripts/build-zipapp.sh
python3 -m build
```

Tests are hermetic: HTTP, pacman, dconf, `gnome-extensions`, clock, and snapshots
are all mocked with temporary XDG directories. GitHub Actions runs Python
3.10/3.12/3.14 tests, Ruff lint/format, schema parsing, example shell syntax, and
an sdist/wheel build plus wheel-install CLI smoke test. The build job asserts that
no `contrib/` files, hook, PKGBUILD, docs, or tests leak into the wheel.

## Limitations

- Discovers filesystem extensions in XDG data directories; extensions compiled
  into GNOME Shell resources are outside scope.
- Does not download or update extensions. Update them through Extension Manager,
  `gnome-extensions`, or your package manager before running `sync`.
- Re-enabling uses the installed metadata; EGO is not allowed to override it.
- Mutating commands (`guard`, `sync`, `restore` without `--dry-run`) require a
  reachable GNOME session. `check` works without one but reports enabled state as
  unknown and conservatively flags incompatible user extensions.
- If `disable-extension-version-validation` is enabled, GNOME may load
  incompatible extensions; the tool warns but still applies its metadata policy.
- Wayland sessions cannot restart GNOME Shell in place; log out/in for Shell or
  extension code changes as needed.

## License

MIT © 2026 Abdallah Ibrahim (0xdain). See [LICENSE](../LICENSE).
