<p align="center">
  <img src="packaging/icons/hicolor/128x128/apps/momw-custom-integrator.png" alt="MOMW Custom Integrator icon" width="128">
</p>

<h1 align="center">MOMW Custom Integrator</h1>

<h3 align="center">Customize Modding-OpenMW mod lists without editing files by hand.</h3>

<p align="center">
  <a href="https://github.com/ktim816/momw-custom-integrator/releases"><img src="https://img.shields.io/github/v/release/ktim816/momw-custom-integrator" alt="Latest release"></a>
  <a href="https://github.com/ktim816/momw-custom-integrator/releases"><img src="https://img.shields.io/github/downloads/ktim816/momw-custom-integrator/total" alt="Total downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/ktim816/momw-custom-integrator" alt="License: MIT"></a>
</p>

A desktop app for customizing [Modding-OpenMW](https://modding-openmw.com) (MOMW)
mod lists. It builds `openmw.cfg` for each pack you have installed, lets you
switch custom mods on and off, sorts plugins and data paths, and adapts your
customization rules when mod folders move or get renamed.

> [!WARNING]
> Custom configurations are an experimental MOMW feature and are not supported
> by the Modding-OpenMW team. This is an independent front-end, not an official
> MOMW project. Check the resulting setup yourself before playing.

## Screenshots

<p align="center">
  <img src="docs/screenshots/packs.png" alt="Pack selection: installed MOMW packs with per-pack state" width="900">
  <img src="docs/screenshots/mods.png" alt="Step 3: custom mods and plugins with on/off toggles" width="900">
  <img src="docs/screenshots/sort.png" alt="Sort result preview: data paths, plugins and TOML tabs" width="900">
</p>

## What it does

The app walks you through three steps: set your paths, pick a mod list and
generate its `openmw.cfg`, then arrange plugins and data paths and write the
result.

Each pack keeps its own state: baseline, auto-blocked plugins, follow refusals
and disable preferences. Switching packs never mixes their state. Before
anything is written, the app checks that the selected pack matches the one
described by the current `openmw.cfg`; if they disagree, it asks for a rebuild
instead of guessing.

Only the active pack's block in `momw-customizations.toml` is rewritten. Other
packs' blocks and unmodelled fields are preserved. When folders move, the Adapt
dialog shows which `removeData` / `removeContent` rules no longer match what is
on disk and rewrites them after your confirmation. Rules of an uninstalled pack
are left alone.

## Features

- **Custom mod toggles per pack.** Switch mods on and off without touching
  files by hand; only the active pack's block in the TOML is rewritten.
- **Plugin sorting through the external MLOX CLI** with a dry-run preview of
  data paths, plugins and the resulting TOML before anything is written.
- **Data-path sorting built in** - no external tool needed for it.
- **Rule adaptation.** When mod folders move or get renamed, see which rules
  no longer match what is on disk and rewrite them after your confirmation.
- **Rule order editor** with per-pack rule-file sections and shared base/user
  rules.
- **Configurator flags dialog** carrying the upstream `--help` text; the list
  source stays locked.
- **One-click downloads.** The app fetches the MLOX CLI and the MOMW tools
  pack itself, sha256-verified, with update and reinstall paths.
- **Rebuild debt tracking.** After changes the app tells you when
  `openmw.cfg` needs a rebuild, and keeps that owed state per pack and site.

## Download and install

Prebuilt packages are attached to the
[GitHub releases](https://github.com/ktim816/momw-custom-integrator/releases):

| Format | Package | Notes |
| :-- | :-- | :-- |
| **Debian / Ubuntu / Mint** | `.deb` | dependencies resolved by apt |
| **Any distro with Flatpak** | `.flatpak` bundle | GNOME runtime; sandbox grants home access |
| **Ubuntu 24.04+ / Mint 22+ / Debian 13+** | `.AppImage` | self-contained, glibc 2.39+; nothing installed |

The MOMW tools pack, `umo` and the MLOX CLI are **not bundled**: they run as
ordinary host processes, and the app downloads them from step 1 (see
[Requirements](#requirements)).

### Debian / Ubuntu / Mint

Install the downloaded `.deb` with `sudo dpkg -i <file>.deb`, then
`sudo apt-get install -f` if dependencies are missing. Or build it yourself
from a checkout:

```bash
V=$(python3 -c "import momw_integrator; print(momw_integrator.__version__)")
./packaging/build-deb.sh "$V"
sudo dpkg -i "build/momw-custom-integrator_${V}_all.deb"
sudo apt-get install -f
```

The package installs a private tree under `/usr/lib/momw-custom-integrator/`,
a `momw-gui` launcher and a desktop entry. Nothing goes into site-packages.

### Flatpak

Install a downloaded bundle with `flatpak install --user <file>.flatpak`.
Building it yourself needs `flatpak-builder` and the GNOME 51 runtime and SDK:

```bash
flatpak-builder --user --force-clean --install build/flatpak \
  packaging/io.github.ktim816.MomwCustomIntegrator.yml
flatpak run --user io.github.ktim816.MomwCustomIntegrator
```

### AppImage

The AppImage bundles Python and the whole GTK stack: nothing is installed and
no runtime is needed. Make it executable and run it:

```bash
chmod +x momw-custom-integrator-<version>-x86_64.AppImage
./momw-custom-integrator-<version>-x86_64.AppImage
```

It is built on Ubuntu 24.04 (noble), so the host needs glibc 2.39 or newer
(Ubuntu 24.04+, Linux Mint 22+, Debian 13+). On older distributions use the
`.deb` or the Flatpak instead.

Building it yourself needs `fakeroot`, `mksquashfs-tools`, `libgtk-3-bin` and
`libglib2.0-bin` on the build host; the script fetches appimage-builder itself
(pinned release, sha256-verified) into `build/`:

```bash
V=$(python3 -c "import momw_integrator; print(momw_integrator.__version__)")
./packaging/build-appimage.sh "$V"
```

### From source

```bash
python3 -m momw_integrator
```

On first run set the paths: mods root, `openmw.cfg`, `momw-customizations.toml`,
the MOMW tools directory, and the MLOX/order directories.

## Requirements

- Python 3.12 with PyGObject and GTK 3: `python3-gi`, `python3-gi-cairo`,
  `python3-cairo`, `gir1.2-gtk-3.0`, `gir1.2-pango-1.0`, `libglib2.0-bin`
- OpenMW and `momw-configurator` (from the MOMW tools pack)
- MLOX rule files and order YAMLs
- `umo` (from the MOMW tools pack): needed for Install/Update of packs,
  Update custom mods and Remove custom mods; the rest of the app works without it

Plugin sorting needs the external MLOX CLI 1.1.5+ (`mlox_linux`, about 97 MB).
It is not bundled with the app or its packages. The easy way is the
**Download MLOX** button on step 1: the app fetches the official release,
verifies its sha256 and installs it into `~/.local/bin/mlox_linux`. Manual
install works too:

```bash
curl -L -o ~/.local/bin/mlox_linux \
  https://github.com/rfuzzo/mlox/releases/download/1.1.5/mlox_linux
chmod +x ~/.local/bin/mlox_linux
```

The app looks for the binary in `~/.local/bin` and on `PATH`. Without a working
MLOX the Sort button stays blocked and tells you why. Sorting data paths does
not need the CLI.

The MOMW tools pack itself is fetched from step 1 too: the **Download Tools
Pack** button downloads the newest release tag from the upstream GitLab
package registry (about 281 MB) into the folder named in the field (default
`~/Modding/momw-tools-pack-linux`). When a newer tag appears the button becomes
**Update Tools Pack**: the pack contents are replaced, while your `.json` and
`.toml` settings are carried into `backup/` inside the new pack and kept across
updates. The `umo` AppImage is re-extracted automatically after an update.
Both download buttons stay in place: while the upstream check runs they read
**Checking version...** and are blocked, and once the installed version is the
newest one they become **Reinstall MLOX** / **Reinstall Tools Pack** - a repair
path for a damaged install.

Developed and tested on Linux Mint (Cinnamon, X11). Other setups are untested.

## Good to know

- The cairo bridge is not pulled in by `python3-gi`. Without `python3-gi-cairo`
  and `python3-cairo` the custom cell renderers cannot draw.
- The Flatpak sandbox grants access to your home folder. If your mods root
  lives elsewhere, grant that path explicitly, for example with Flatseal.
- The first launch can be slow on a mechanical disk while runtime libraries
  enter the page cache. Later launches are fast.
- Rule fragments are pack-relative (`ModPatches/SomeMod/01 Core`), not absolute
  paths.
- Comments starting with `# momw:` in momw-customizations.toml are service
  markers: they delimit the regions the app regenerates (inserts, generated
  relocation) and mark managed removeContent lines. Do not edit or remove
  them; everything outside the marked regions is yours and is preserved
  byte-for-byte. Older files with the previous marker style are upgraded
  automatically on the first write.
- Back up your own data. Settings, rules and customizations live outside the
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
