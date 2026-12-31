# gnome-ext-guard

[![CI](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Check, back up, and safely disable incompatible GNOME Shell extensions before a
desktop upgrade, then re-enable them once they support the running GNOME Shell.

Built for Arch/CachyOS, Fedora, and Ubuntu/Debian. Python 3.10+, **zero runtime
dependencies**, and uses only standard desktop tools (`gnome-shell`,
`gnome-extensions`, `dconf`, and optionally `pacman -Qu`).

## Demo

_No screenshot committed yet._ Capture `gnome-ext-guard check --target 52` with
one real extension, save it as `docs/demo.png`, and replace this paragraph with
`![gnome-ext-guard check output](docs/demo.png)`.

## Why

During a major GNOME upgrade (for example 51 → 52), extensions written for the
old Shell can fail to load or cause desktop errors. `gnome-ext-guard` bridges the
gap between package upgrades and extension updates:

- `check` shows what will work before or after an upgrade.
- `guard` takes a checksummed backup and disables only incompatible **enabled
  user extensions**.
- `sync` re-enables only extensions that `guard` disabled, once their installed
  metadata supports the running Shell.
- `restore` brings back extension settings and enabled/disabled lists, with an
  automatic pre-restore backup and an incompatibility safety filter.

## Install

### pipx (recommended for an unmanaged CLI)

```sh
pipx install git+https://github.com/0xdain/gnome-ext-guard.git
# or from a checkout:
pipx install .
```

### venv

```sh
python3 -m venv ~/.local/share/gnome-ext-guard-venv
~/.local/share/gnome-ext-guard-venv/bin/pip install .
~/.local/share/gnome-ext-guard-venv/bin/gnome-ext-guard --version
```

### Arch Linux / AUR

[`contrib/PKGBUILD`](contrib/PKGBUILD) is a manually maintained template using
`python-build`, `python-installer`, `python-wheel`, `python-setuptools`, and a
`check()` test run. It is marked `TODO` until the `v1.0.0` tag exists and its
SHA-256 is filled in with `updpkgsums`. No AUR package is published yet.

Distro packaging only needs a standard PEP 517 build (`python -m build`), the
`gnome-ext-guard` console script, and the MIT license. `dconf` and
`gnome-extensions` come with GNOME; `pacman` is optional and used only for
pending-update detection.

## Quick start

```sh
# Inspect against a pending pacman update, or the running Shell when none exists
gnome-ext-guard check

# Check a future version explicitly (also useful on Fedora/Ubuntu)
gnome-ext-guard check --target 52

# Back up and disable incompatible enabled user extensions
gnome-ext-guard guard --dry-run
gnome-ext-guard guard                 # target comes from a pending gnome-shell update
gnome-ext-guard guard --target 52     # explicit target when none is pending

# After upgrading GNOME and updating extensions
gnome-ext-guard sync --dry-run
gnome-ext-guard sync

# Restore a snapshot (latest by default); an automatic pre-restore backup is saved
gnome-ext-guard restore --dry-run
gnome-ext-guard restore
gnome-ext-guard restore 20261230T200500123456Z-a1b2c3d4
```

Example `check` output:

```text
Running GNOME Shell: 51.2 (family 51)
Pending gnome-shell upgrade: gnome-shell 1:51.2-1 -> 1:52.0-1 (pacman -Qu)
Target: 52 (source: pacman -Qu)
Extension version validation: enabled

NAME          UUID                           SCOPE   ENABLED  LOCAL  EGO   STATUS            GUARD
------------  -----------------------------  ------  -------  -----  ----  ----------------  -----
Dash to Dock  dash-to-dock@micxgx.gmail.com  user    yes      no     v112  update available  -
System Ext    system@example.gnome           system  yes      no     none  incompatible      -
Manual Build  manual@example                 user    yes      yes    -     compatible        -

3 extensions: 1 compatible, 1 update available, 1 incompatible, 0 unknown.

Action needed: 1 enabled user extension is not compatible with GNOME Shell 52.
Run: gnome-ext-guard guard --target 52 --dry-run
```

## How compatibility is decided

The installed `metadata.json` `shell-version` list is authoritative: it is what
GNOME Shell validates when loading an extension. `extensions.gnome.org` is
advisory and tells you whether a compatible release exists.

| Installed metadata supports target | EGO supports target | Status | `guard` action |
| --- | --- | --- | --- |
| yes | either | compatible | none |
| no | yes | update available | disable if enabled user extension |
| no | no / unlisted / API error | incompatible | disable if enabled user extension |
| unreadable or no usable versions | any | unknown | none; reported and left untouched |

This means `guard` and `sync` safety decisions work offline. EGO is queried by
`check`, and by `sync` only to explain whether an update is available for
extensions that must stay guarded. EGO compatibility is read only from
`shell_version_map[<family>]`; top-level version fields are deliberately ignored
because they can fall back to the newest release for an unsupported Shell.

`check` also reads `/org/gnome/shell/disable-extension-version-validation`. If it
is `true`, human output shows a non-fatal warning and JSON reports
`version_validation.disabled: true`, because GNOME may load extensions that
would normally fail its version check. Guarding still uses installed metadata.

## Commands

| Command | Purpose |
| --- | --- |
| `check [--target VER] [--json]` | Report local and EGO compatibility for user and system extensions |
| `guard [--target VER] [--dry-run]` | Snapshot settings and disable incompatible enabled user extensions |
| `sync [--dry-run]` | Re-enable guarded extensions once installed metadata supports the running Shell |
| `restore [SNAPSHOT] [--dry-run]` | Restore a snapshot with an automatic backup and safety filter |

### `check [--target VERSION] [--json]`

Target precedence: `--target`, then a pending `gnome-shell` update from
`pacman -Qu`, then the running Shell. Accepts `52`, `52.1` (family `52`), and
legacy `3.38` (family `3.38`). Missing/failing pacman, dconf, or EGO is never
fatal. Displays name, UUID, user/system scope, live enabled state, local target
support, EGO release, status, and guard state. System extensions are shown but
never modified.

`--json` writes only JSON to stdout (diagnostics go to stderr). JSON includes
`schema_version: 1`, running/pending/target information, live-state availability,
`version_validation`, extension rows, and summary counts. The schema is
[`docs/check-output.schema.json`](docs/check-output.schema.json).

### `guard [--target VERSION] [--dry-run]`

Target precedence: `--target`, then a pending `gnome-shell` update. If neither is
available it exits `2` and asks for `--target` instead of guessing against the
already-running version.

A real run takes an exclusive lock, creates a complete checksummed snapshot, and
only then disables each candidate with `gnome-extensions disable`. It never
touches system extensions, already-disabled extensions, unknown-metadata
extensions, or the user's own disabled list. A crash-safe ledger entry is written
before each disable and finalized after verification.

### `sync [--dry-run]`

Reconsiders **only** ledger entries created by `guard` or restore's safety filter:
installed metadata now supports the running family → enable and verify; already
enabled or no longer installed → release the entry; still incompatible → keep
guarded and report EGO update availability when known. If enabling succeeds but
verification fails, it rolls back with `disable` and keeps the extension guarded.

### `restore [SNAPSHOT] [--dry-run]`

Defaults to the latest snapshot. Snapshots are validated (manifest schema,
allowed files, SHA-256 checksums) before anything changes. A real restore first
saves an automatic `pre-restore` snapshot of current state and ledger, then
resets and reloads `/org/gnome/shell/extensions/`, restores the enabled/disabled
lists (or leaves them unset if they were unset), and restores the snapshot's
ledger. If any step fails, it attempts to roll back the settings, lists, and
ledger from the automatic snapshot and reports both snapshot IDs on failure.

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

Snapshot IDs are UTC microsecond timestamps plus random hex, so lexicographic
order is chronological even for back-to-back snapshots.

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
  a 5s kill grace using `timeout`, and guarantees `exit 0` via a trap and final
  statement, so it fails open and never aborts an upgrade;
- skips silently when the configured user has no live session bus.

Manual setup: review `GUARD_USER`/`GUARD_TARGET`, install the wrapper as
`root:root` mode `0755` at `/usr/local/libexec/gnome-ext-guard-pacman`, install
the CLI system-wide as a root-owned non-group/world-writable binary, then install
the hook as `root:root` mode `0644` at
`/etc/pacman.d/hooks/gnome-ext-guard.hook`. Test with `check` and
`guard --dry-run` first.

Residual risk: this is an example, not a sandbox. Root can modify the wrapper and
hook; keep them root-owned. The hook runs the configured user's own CLI as that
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
python3 -m json.tool docs/check-output.schema.json >/dev/null
python3 -m build
```

Tests are hermetic: HTTP, pacman, dconf, `gnome-extensions`, clock, and snapshots
are all mocked with temporary XDG directories. GitHub Actions runs Python
3.10/3.12/3.14 tests, Ruff lint/format, schema parsing, example shell syntax, and
an sdist/wheel build plus wheel-install CLI smoke test. The build job also asserts
that no `contrib/` files, hook, PKGBUILD, or tests leak into the wheel.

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

MIT © 2026 Abdallah Ibrahim (0xdain). See [LICENSE](LICENSE).
