# gnome-ext-guard

[![CI](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/0xdain/gnome-ext-guard)](https://github.com/0xdain/gnome-ext-guard/releases)

Keep your GNOME Shell extensions safe across major upgrades: check what will
break, back up settings, pause only incompatible user extensions, then bring them
back. Python 3.10+, zero dependencies, for Arch/CachyOS, Fedora, Ubuntu/Debian.

![gnome-ext-guard check --target 52](docs/demo.png)

*Real `check --target 52` output. Refresh the demo by saving a capture to `docs/demo.png`.*

## Install

```sh
# Recommended: isolated CLI install
pipx install git+https://github.com/0xdain/gnome-ext-guard.git
# Or with uv
uv tool install git+https://github.com/0xdain/gnome-ext-guard.git
# Or standalone executable from Releases (needs only python3)
mkdir -p ~/.local/bin
curl -fLo ~/.local/bin/gnome-ext-guard \
  https://github.com/0xdain/gnome-ext-guard/releases/latest/download/gnome-ext-guard
chmod +x ~/.local/bin/gnome-ext-guard
# Make sure ~/.local/bin is on your PATH.
```

**Arch Linux:** [`contrib/PKGBUILD`](contrib/PKGBUILD) is a manually maintained
template using standard Python packaging. Fill in its `TODO` tag/SHA-256 with
`updpkgsums`; no AUR package is published yet.

Run `gnome-ext-guard` with no arguments for a friendly quick start.

## 3-Command workflow

### 1. Check what will work

```sh
gnome-ext-guard check              # uses a pending pacman gnome-shell update, or the running Shell
gnome-ext-guard check --target 52  # check a specific future version on any distro
```

`check` exits `1` when an enabled user extension needs attention. Add `--json`
for scripts.

### 2. Back up and pause incompatible extensions

```sh
gnome-ext-guard guard --target 52 --dry-run   # preview; changes nothing
gnome-ext-guard guard --target 52             # back up first, then pause safely
```

On Arch/CachyOS, a pending `gnome-shell` update is detected automatically, so
`gnome-ext-guard guard` works without `--target`. Only enabled **user**
extensions are paused; system and already-disabled extensions are untouched.

### 3. Bring them back after updating

```sh
gnome-ext-guard sync --dry-run   # see what is ready
gnome-ext-guard sync             # re-enable guarded extensions that now support GNOME
```

### Snapshots and rollback

```sh
gnome-ext-guard snapshots                    # list backups, newest first
gnome-ext-guard restore --dry-run            # preview restoring the latest snapshot
gnome-ext-guard restore                      # restore latest (saves a pre-restore backup first)
gnome-ext-guard restore <snapshot-id>        # restore a specific snapshot from `snapshots`
```

Every backup is checksummed. `restore` never re-enables a user extension that is
incompatible with the running GNOME Shell; `sync` can enable it later.

## Uninstall

```sh
pipx uninstall gnome-ext-guard       # pipx install
uv tool uninstall gnome-ext-guard    # uv install
rm -f ~/.local/bin/gnome-ext-guard   # standalone executable
rm -rf ~/.local/state/gnome-ext-guard  # optional: remove snapshots and guard state
```

## Learn more

- [`docs/advanced.md`](docs/advanced.md) — safety model, state layout, exit codes,
  JSON details, release/zipapp builds, packaging, and optional pacman hook security.
- [`docs/check-output.schema.json`](docs/check-output.schema.json) — JSON schema
  for `check --json`.
- [`contrib/PKGBUILD`](contrib/PKGBUILD) — Arch packaging template.
- `contrib/gnome-ext-guard.hook` and `contrib/gnome-ext-guard-pacman` — opt-in
  examples only; nothing installs or enables them automatically.

## License

MIT © 2026 Abdallah Ibrahim (0xdain). See [LICENSE](LICENSE).
