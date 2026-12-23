## 0.7.0
**Features**
- Plugin sorting via the external MLOX CLI; .omwscripts sorted by an internal rule pass; configurator-generated artifacts pinned to the plugin tail.
- GENERATED class: owner-editable marks staged in Pending until Apply; managed TOML relocation entries survive a pack-state prune.
- Baseline auto-fetched from the site cfg-generator API per (pack, site); Rebuild Config is the only openmw.cfg writer.
- Per-pack state and per-pack mlox rule files; rule order dialog with per-pack fold groups.
- In-app rule editor with lint and highlighting; data rules follow the mlox guidelines (wildcards, <VER>, [NearEnd]/[NearStart]).
- Embedded terminal with Accept/Reject verdicts; umo runs from a one-time AppImage extraction; subset/skip folder picker.
- Tools Pack download/update; OpenMW version check on both Release and Beta sites.
- Snapshot ring for TOML and openmw.cfg writes; backup slots next to the live file.
- Unmanaged custom mods supported; Last updated column with Nemo dates; new gold app icon.
**Fixes**
- Write-path and scan hardening: busy release on any worker exception, byte-faithful backups, single-pass scans, unreadable-folder reporting.
- Sort result stays truthful under MLOX semantics; non-unique base anchors are warned.
- Window close is blocked while a job owns the app; HTTP response size capped; atomic state writes.
**Packaging**
- AppImage is the third release format (glibc >= 2.39); Flatpak moved to the lean freedesktop 26.08 runtime.
Full changelog: https://github.com/ktim816/momw-custom-integrator/compare/v0.5.3...v0.7.0

## 0.5.3
**Features**
- Refresh and Rebuild keep separate flag profiles; opening the flags dialog no longer overwrites the stored set.
- umo defaults: sync + no-notifications (verbose dropped).
- The site index is the single list source; the local catalog is gone.
**Fixes**
- Installed status stays disk-derived when the catalog is empty.
- Focus: the main window is raised when the chain lands on step 3; app windows stay above unrelated windows when the terminal opens.
Full changelog: https://github.com/ktim816/momw-custom-integrator/compare/v0.5.2...v0.5.3
