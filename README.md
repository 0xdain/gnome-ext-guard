# gnome-ext-guard

[![CI](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/0xdain/gnome-ext-guard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/0xdain/gnome-ext-guard)](https://github.com/0xdain/gnome-ext-guard/releases)

GNOME updates break extensions. This tool checks installed metadata and extensions.gnome.org,
backs up settings, disables incompatible ones before updating, and turns them back on later.
Works on Arch/CachyOS, Fedora, and Ubuntu/Debian; needs Python 3.10 or newer and no dependencies.

![gnome-ext-guard check --target 52](docs/demo.png)

*Real `check --target 52` output on GNOME Shell 51.2.*
## Install

Pick one:

System-wide `/usr/local/bin` (needs python3; works in bash, zsh, fish; SHA256SUMS on Releases):
```sh
sudo curl -fLo /usr/local/bin/gnome-ext-guard https://github.com/0xdain/gnome-ext-guard/releases/latest/download/gnome-ext-guard
sudo chmod +x /usr/local/bin/gnome-ext-guard
```
No sudo, per-user `~/.local/bin`:
```sh
mkdir -p ~/.local/bin
curl -fLo ~/.local/bin/gnome-ext-guard \
  https://github.com/0xdain/gnome-ext-guard/releases/latest/download/gnome-ext-guard
chmod +x ~/.local/bin/gnome-ext-guard
```
Add `~/.local/bin` to PATH if needed: bash/zsh `export PATH="$HOME/.local/bin:$PATH"`;
fish `fish_add_path ~/.local/bin`.
pipx:
```sh
pipx install git+https://github.com/0xdain/gnome-ext-guard.git
```
uv:
```sh
uv tool install git+https://github.com/0xdain/gnome-ext-guard.git
```

**Arch Linux:** [`contrib/PKGBUILD`](contrib/PKGBUILD) is a template using standard Python packaging;
fill in its `TODO` tag/SHA-256 with `updpkgsums` (no AUR package yet). Run `gnome-ext-guard` with no
arguments to see your setup and main commands.
## 3-Command workflow
### 1. Check compatibility
```sh
gnome-ext-guard check              # pending update, or the running Shell
gnome-ext-guard check --target 52  # check a specific version
```
`check` exits `1` when an enabled user extension needs attention. Add `--json` for scripts.
### 2. Back up and disable incompatible extensions
```sh
gnome-ext-guard guard --target 52 --dry-run   # preview only
gnome-ext-guard guard --target 52             # save a snapshot, then disable
```
On Arch/CachyOS pending `gnome-shell` updates are detected automatically. Only enabled user extensions are touched.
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
Snapshots are checksummed. `restore` skips extensions incompatible with the running Shell; `sync` can enable them later.
## Uninstall

Pick one:

System-wide `/usr/local/bin`:
```sh
sudo rm -f /usr/local/bin/gnome-ext-guard
```
Per-user `~/.local/bin`:
```sh
rm -f ~/.local/bin/gnome-ext-guard
```
pipx:
```sh
pipx uninstall gnome-ext-guard
```
uv:
```sh
uv tool uninstall gnome-ext-guard
```
Optional state removal:
```sh
rm -rf ~/.local/state/gnome-ext-guard
```

Details: [`docs/advanced.md`](docs/advanced.md) (safety model, state, exit codes, JSON, packaging,
optional pacman hook), [`docs/check-output.schema.json`](docs/check-output.schema.json), and
[`contrib/PKGBUILD`](contrib/PKGBUILD) (Arch template). Hook examples in `contrib/` are manual only.

## License
Built with AI assistance and tested live on GNOME Shell 51.2. MIT (c) 2026 Abdallah Ibrahim (0xdain). See [LICENSE](LICENSE).
