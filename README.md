# momw-custom-integrator

A GTK3 desktop app for managing [Modding-OpenMW](https://modding-openmw.com) (MOMW)
mod-list customizations: per-pack `openmw.cfg` generation, custom mod enable/disable,
and adaptation of `momw-customizations.toml` rules when a pack's folder layout changes.

> **Warning**
> Custom configurations are an experimental MOMW feature and are **not supported by
> the Modding-OpenMW team**. This is an independent front-end, not an official MOMW
> project. You are responsible for validating the resulting setup.

## Features

- **Per-pack isolation.** Each mod list keeps its own baseline snapshot, auto-blocked
  plugins, follow refusals, base plugin homes and disable preferences. Switching packs
  never mixes their state.
- **Sync gate.** The selected pack and the pack described by the current `openmw.cfg`
  must agree before Apply / Adapt / Sort run. Otherwise the app asks for a rebuild
  instead of writing mixed data.
- **Rule adaptation.** `removeData` / `removeContent` rules are matched against what is
  actually on disk and rewritten when folders move or get renamed. Rules belonging to a
  pack that is not installed are left untouched, never proposed for deletion.
- **Span-scoped TOML editing.** Only the active pack's `[[Customizations]]` block is
  rewritten. Other packs' blocks, and fields the app does not model, are preserved.
- **Custom mods.** Scans `custom/` and `custom/umo/`, tracks newly appeared entries, and
  lets you enable or disable them per pack.
- **cfg preview.** A merge dialog shows the simulated result (base order plus inserts)
  before anything is written.
- **Terminal jobs.** Runs `momw-configurator` and `umo` with per-pack flags and
  classifies the outcome.

## Requirements

| Component                     | Notes                                                 |
| ----------------------------- | ----------------------------------------------------- |
| Python 3.12                   |                                                       |
| PyGObject + GTK 3             | Debian/Mint/Ubuntu: `python3-gi`, `gir1.2-gtk-3.0`    |
| OpenMW                        | the game itself                                       |
| momw-configurator             | required to generate `openmw.cfg`                     |
| MLOX rule files + order YAMLs | required for cfg generation; paths are set in the app |
| umo                           | optional, for downloading custom mods                 |

Developed and tested on Linux Mint (Cinnamon, X11). Other platforms are untested.

## Installation

### Debian / Ubuntu / Mint (.deb)

Build the package from a clone, then install it:

```bash
./packaging/build-deb.sh 0.1.0
sudo dpkg -i build/momw-custom-integrator_0.1.0_all.deb
sudo apt-get install -f
```

The package installs a private application tree under
`/usr/lib/momw-custom-integrator/`, a `momw-gui` launcher in `/usr/bin`, and a
desktop entry. Nothing goes into Python's site-packages, so the generic `gui`
package name cannot collide with other software.

Runtime dependencies declared by the package: `python3 (>= 3.12)`, `python3-gi`,
`python3-gi-cairo`, `python3-cairo`, `gir1.2-gtk-3.0`, `gir1.2-pango-1.0`,
`libglib2.0-bin`. The cairo bridge matters: `python3-gi` does not pull it, and
without it GTK cannot hand cairo contexts to the custom cell renderers.

### Flatpak

Build and install from a clone; needs `flatpak-builder` plus the GNOME 51
runtime and SDK:

```bash
flatpak-builder --user --force-clean --install build/flatpak \
  packaging/io.github.ktim816.MomwCustomIntegrator.yml
flatpak run --user io.github.ktim816.MomwCustomIntegrator
```

The sandbox is granted `--filesystem=home` and
`--talk-name=org.freedesktop.Flatpak`: the app writes `~/.config/openmw`, works on
your mods root, and runs the external MOMW tools as host processes. If your mods
root lives outside your home directory, grant that path explicitly, e.g. with
Flatseal.

The first launch can be slow on a mechanical disk while the runtime libraries
are read into the page cache. Later launches match the .deb.

### Running from source

```bash
python3 scripts/momw-gui.py
```

Requires the same runtime packages listed above.

### First run

Set the paths on the Paths screen: mods root, `openmw.cfg`,
`momw-customizations.toml`, the MOMW tools directory, and the MLOX/order
directories. They are stored in `settings.json`; nothing user-specific is written
inside the installation directory.

## Where data lives

| Data                     | Location                                               |
| ------------------------ | ------------------------------------------------------ |
| Customizations           | `~/.config/openmw/momw-customizations.toml`            |
| OpenMW config            | `~/.config/openmw/openmw.cfg`                          |
| App settings and caches  | `~/.config/momw-custom-integrator/`                    |
| Per-pack state           | `~/.config/momw-custom-integrator/<store>/<pack>.json` |
| MLOX rules / order YAMLs | wherever you point the app, e.g. `~/Modding/mlox`      |
| Mods                     | your mods root, e.g. `~/Modding/mwmods`                |

Per-pack stores: `baseline/`, `auto-off-plugins/`, `plugin-follow-optout/`,
`base-plugin-homes/`, `custom-off/`. Shared: `settings.json`, `momw_api.json`, and
`state.json` (discovery cache and known entries).

Rule directories are deliberately kept outside the repository, so git does not back
them up. Snapshot everything the repository does not cover:

```bash
python3 scripts/snapshot_state.py                      # timestamped snapshot
python3 scripts/snapshot_state.py --list
python3 scripts/snapshot_state.py --restore <stamp>
```

## Customizations rules

The file format is the upstream MOMW one; see `docs/momw-customizations-readme.org`.
Two conventions this app relies on:

- `removeData` / `removeContent` values are **pack-relative fragments**
  (e.g. `ModPatches/SomeMod/01 Core`), not absolute paths.
- One `[[Customizations]]` block per `listName`. The `.insert` / `.replace` / `.append`
  sub-tables bind to the nearest preceding block heading. Block order does not matter;
  application order is invariably insertions, then replacements, then removals.

## Diagnostics

Read-only checks; none of them modify the TOML or the app state.

| Command                                               | Purpose                                                      |
| ----------------------------------------------------- | ------------------------------------------------------------ |
| `python3 scripts/audit_lists.py`                      | TOML blocks and per-pack state scoping                       |
| `python3 scripts/survey_packs.py`                     | per pack: installed, baseline, rules needing attention       |
| `python3 scripts/diagnose_rule.py --sweep`            | exits 1 if an existing folder is reported missing            |
| `python3 scripts/check_switch.py`                     | selected pack vs the pack in `openmw.cfg`                    |
| `python3 scripts/check_session.py`                    | pack-session verdicts, including hypothetical switches       |
| `python3 scripts/dialog_harness.py --preset grouping` | dialog smoke test with synthetic data                        |
| `python3 scripts/tidy.py`                             | clear `__pycache__`, flag `.bak` copies, report dead symbols |

## Development

Trunk-based git: `main` is always working, one short-lived branch per task, atomic
commits merged back in the same session. Conventional Commits (`feat:`, `fix:`,
`refactor:`, `chore:`, `docs:`, `test:`), with the passing verify command named in the
commit body. No commit on a red check.

Architecture notes live in `docs/PROJECT_NOTES.md`; agent working rules in `AGENTS.md`.

## License

To be decided.

## Acknowledgements

The Modding-OpenMW team for the mod lists, `momw-configurator`, `umo`,
