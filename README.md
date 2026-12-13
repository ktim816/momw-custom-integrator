# momw-custom-integrator

A GTK3 desktop app for managing [Modding-OpenMW](https://modding-openmw.com) (MOMW)
mod-list customizations: per-pack `openmw.cfg` generation, custom mod enable/disable,
and adaptation of `momw-customizations.toml` rules when a pack's folder layout changes.

> **Warning**
> Custom configurations are an experimental MOMW feature and are **not supported by
> the Modding-OpenMW team**. This is an independent front-end, not an official MOMW
> project. You are responsible for validating the resulting setup.

## How it works

Three steps: set paths, pick a mod list and generate its `openmw.cfg`, then arrange
plugins and data paths and write the result.

- **Per-pack isolation.** Each mod list keeps its own baseline, auto-blocked plugins,
  follow refusals and disable preferences. Switching packs never mixes their state.
- **Sync gate.** The selected pack and the pack described by the current `openmw.cfg`
  must agree before anything is written; otherwise the app asks for a rebuild.
- **Span-scoped TOML editing.** Only the active pack's `[[Customizations]]` block is
  rewritten. Other packs' blocks and unmodelled fields are preserved.
- **Rule adaptation.** `removeData` / `removeContent` rules are matched against what is
  on disk and rewritten when folders move. Rules of an uninstalled pack are left alone.

## Requirements

Python 3.12, PyGObject + GTK 3 (`python3-gi`, `python3-gi-cairo`, `python3-cairo`,
`gir1.2-gtk-3.0`, `gir1.2-pango-1.0`, `libglib2.0-bin`), OpenMW, `momw-configurator`,
MLOX rule files and order YAMLs. `umo` is optional, for downloading custom mods.

Plugin sorting needs the external **MLOX CLI 1.1.5+** (`mlox_linux`, ~97 MB). It is
not bundled with the app or its packages. Press **Download MLOX** on step 1: the
app fetches the official release, verifies its sha256 and installs it into
`~/.local/bin/mlox_linux`. Manual install works too:

```bash
curl -L -o ~/.local/bin/mlox_linux \
  https://github.com/rfuzzo/mlox/releases/download/1.1.5/mlox_linux
chmod +x ~/.local/bin/mlox_linux
```

The app auto-detects the binary in `~/.local/bin` or on `PATH`; without a valid
MLOX the Sort button stays blocked with the reason. Data-path sorting does not
need the CLI.

Developed and tested on Linux Mint (Cinnamon, X11). Other platforms are untested.

## Build and install

### Debian / Ubuntu / Mint

```bash
V=$(python3 -c "import momw_integrator; print(momw_integrator.__version__)")
./packaging/build-deb.sh "$V"
sudo dpkg -i "build/momw-custom-integrator_${V}_all.deb"
sudo apt-get install -f
```

Installs a private tree under `/usr/lib/momw-custom-integrator/`, a `momw-gui`
launcher and a desktop entry. Nothing goes into site-packages.

### Flatpak

Needs `flatpak-builder` and the GNOME 51 runtime and SDK.

```bash
flatpak-builder --user --force-clean --install build/flatpak \
  packaging/io.github.ktim816.MomwCustomIntegrator.yml
flatpak run --user io.github.ktim816.MomwCustomIntegrator
```

### From source

```bash
python3 -m momw_integrator
```

On first run set the paths: mods root, `openmw.cfg`, `momw-customizations.toml`,
the MOMW tools directory, and the MLOX/order directories.

## Pitfalls

- **The cairo bridge is not pulled by `python3-gi`.** Without `python3-gi-cairo` and
  `python3-cairo` the custom cell renderers cannot draw.
- **Flatpak and mods outside home.** The sandbox grants `--filesystem=home`. If your
  mods root lives elsewhere, grant that path explicitly, e.g. with Flatseal.
- **First launch can be slow on a mechanical disk** while runtime libraries enter the
  page cache. Later launches are fast.
- **Rule fragments are pack-relative** (`ModPatches/SomeMod/01 Core`), not absolute paths.
- **Back up your own data.** Settings, rules and customizations live outside the
  repository, so git does not cover them.

## Where data lives

| Data                             | Location                                    |
| -------------------------------- | ------------------------------------------- |
| Customizations                   | `~/.config/openmw/momw-customizations.toml` |
| OpenMW config                    | `~/.config/openmw/openmw.cfg`               |
| Settings, caches, per-pack state | `~/.config/momw-custom-integrator/`         |
| MLOX rules / order YAMLs         | wherever you point the app                  |

## License

MIT - see [LICENSE](LICENSE).

## Acknowledgements

The Modding-OpenMW team for the mod lists, `momw-configurator` and `umo`.
