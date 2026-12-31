# gnome-ext-guard

[![CI](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/0xdain/gnome-ext-guard)](https://github.com/0xdain/gnome-ext-guard/releases)

GNOME updates break extensions. This tool checks installed metadata and
extensions.gnome.org, backs up settings, disables incompatible ones before
updating, and turns them back on later. Works on Arch/CachyOS, Fedora, and
Ubuntu/Debian; needs Python 3.10 or newer and no third-party packages.

![gnome-ext-guard check --target 52](docs/demo.png)

*Real `check --target 52` output on GNOME Shell 51.2.*

## Install
Pick one:

```sh
# pipx (isolated install)
pipx install git+https://github.com/0xdain/gnome-ext-guard.git
# uv
uv tool install git+https://github.com/0xdain/gnome-ext-guard.git
# standalone executable from Releases (needs python3; SHA256SUMS is on the Releases page)
mkdir -p ~/.local/bin
curl -fLo ~/.local/bin/gnome-ext-guard \
  https://github.com/0xdain/gnome-ext-guard/releases/latest/download/gnome-ext-guard
chmod +x ~/.local/bin/gnome-ext-guard  # keep ~/.local/bin on your PATH
```

**Arch Linux:** [`contrib/PKGBUILD`](contrib/PKGBUILD) is a manually maintained
template using standard Python packaging. Fill in its `TODO` tag and SHA-256 with
`updpkgsums`; there is no AUR package yet.

Run `gnome-ext-guard` with no arguments to see your setup and main commands.

## 3-Command workflow

### 1. Check compatibility

```sh
gnome-ext-guard check              # pending pacman gnome-shell update, or the running Shell
gnome-ext-guard check --target 52  # check a specific version
```

`check` exits `1` when an enabled user extension needs attention. Add `--json` for scripts.

### 2. Back up and disable incompatible extensions

```sh
gnome-ext-guard guard --target 52 --dry-run   # preview only
gnome-ext-guard guard --target 52             # save a snapshot, then disable
```

On Arch/CachyOS a pending `gnome-shell` update is detected automatically, so
`gnome-ext-guard guard` works without `--target`. Only enabled user extensions
are touched; system and already-disabled extensions are left alone.

### 3. Re-enable them after updating

```sh
gnome-ext-guard sync --dry-run   # preview
gnome-ext-guard sync             # re-enable extensions that now support the running GNOME version
```

### Snapshots and restore

```sh
gnome-ext-guard snapshots                 # list snapshots, newest first
gnome-ext-guard restore --dry-run         # preview the latest restore
gnome-ext-guard restore                   # restore latest (backs up current state first)
gnome-ext-guard restore <snapshot-id>     # restore a specific snapshot
```

Snapshots are checksummed. `restore` will not re-enable a user extension that is
incompatible with the running GNOME Shell; `sync` can enable it later.

## Uninstall
Pick one:

```sh
pipx uninstall gnome-ext-guard
uv tool uninstall gnome-ext-guard
rm -f ~/.local/bin/gnome-ext-guard
rm -rf ~/.local/state/gnome-ext-guard  # optional: remove snapshots and guard state
```

## More details

- [`docs/advanced.md`](docs/advanced.md): safety model, state, exit codes, JSON, builds,
  packaging, and the optional pacman hook.
- [`docs/check-output.schema.json`](docs/check-output.schema.json): JSON schema for `check --json`.
- [`contrib/PKGBUILD`](contrib/PKGBUILD): Arch packaging template. The hook and wrapper
  examples in `contrib/` are manual only; nothing installs them automatically.

## License

Built with AI assistance and tested live on GNOME Shell 51.2.

MIT (c) 2026 Abdallah Ibrahim (0xdain). See [LICENSE](LICENSE).
