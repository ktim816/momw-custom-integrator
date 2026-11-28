# Project notes — distilled, durable facts

Read on demand. AGENTS.md carries the short contract; this file carries detail.

## Environment
- Mods root: ~/Modding/mwmods (resolved from settings.json mods_dir)
- Packs: expanded-vanilla (installed, configured), i-heart-vanilla (TOML block
  only, not installed). umo/ and custom/ hold user mods, shared across packs.
- TOML: ~/.config/openmw/momw-customizations.toml
- App state: ~/.config/momw-custom-integrator/

## Core module map
- pipeline.run(): collect_lists() -> active_pack(cfg) gives the pack the CURRENT
  cfg describes; target_list() reads settings active_list (the intended pack).
  build_toml(..., list_name=target_list() or cfg_pack).
- toml_writer: _blocks(text) yields (listName, start, end) spans per plain
  [[Customizations]]; strip_inserts/_merge_removals/build_toml accept list_name
  and edit only that span; _infer_list falls back to insert-path pack names.
- customizations.collect_removes(doc, list_name=None): filters by pack when given.
- rule_migration.analyze(rules, base_paths, root): covering-key match of
  normalized relative fragments; guards return [] when base_paths empty.
  Absolute rules are relpath'd against root first. survey_packs(doc, mods_dir)
  reports installed/baseline/actionable per pack, skipping uninstalled ones.
- baseline: per-pack files baseline/<pack>.json; load(pack) falls back to the
  legacy shared file only when it belongs to that pack; capture writes per-pack.
- plugin_follow: set_active_list(name) scopes auto/optout registries to
  <dir>/<pack>.json; tags stay "kind:plugin" (no list in the tag itself).
  refuse_follow + follow_path_blocks(m, pending, enable, paths_changed) live here;
  the latter returns (count, touched), save_auto/save_optout are unconditional.
  App delegate keeps kind/model/homes guards BEFORE pending_edits() (scoping order),
  then _refresh_effective + patch_pending under `patch`.
- session: PackSession.select()/clear() are the only active_list writers; they
  save settings at once and scope plugin_follow eagerly. evaluate_sync(selected,
  cfg_data) is the shared verdict: pack_from_cfg (dominant cfg prefix) vs the
  selection, TOML-first only as vanilla fallback.
- rule_coverage: Caches dataclass + isdir/base_rel_keys/base_rule_index/
  plugin_locations/rule_report; App keeps thin delegates over self._caches.
  invalidate() preserves plugin_raw (rebuilt by plugin_locations, not invalidate).
- pending_rules: rel_key/rule_ancestors/expand_for_enable/collapse_for_disable/
  pack_fingerprint/refresh_effective/custom_enabled. App delegates keep the model
  guards: _refresh_effective guards BEFORE pending_edits() (follow scoping side effect).
- model: base_paths_for (baseline first, cfg prefix fallback) + homes_from_cache
  (custom cache + per-pack base-plugin-homes read) + build_model (assembles the
  17-key model dict; ensure() is memory-only, plugin_homes reused by reference).
  App._build_model delegate owns the GUI tail (_sync_actions + mods.load/refresh_pending).
- blacklist.scan_plugin_homes(pack=...): per-pack base-plugin-homes/<pack>.json,
  atomic tmp+replace; pack=None is memory-only. The ensure_mods worker scans the
  pack's base paths at step-3 load (scan_pack payload), so homes are pack-correct
  before _build_model; custom/ scan stays shared in state.json custom_cache.
  _build_model skips other known packs' cfg paths and reuses homes only for the
  same pack name.
- commands: pure terminal command/path builders (umo_command, configurator_command,
  cfg_file, artifact_stamp, pack_root, has_tool, remove_command); App keeps delegates.
  terminal.classify_outcome(title, code, error, artifact_changed, partial_ok, verdict)
  is the job decision ladder; _run_terminal computes lazy partial/verdict then maps
  ok/warn→on_ok, cancelled/fail→refresh_all.
- discovery: packs_from_catalog(mods_dir, custom_packs) + apply_catalog(packs) +
  configured_packs(packs, cfg_data, mods_dir, active, existing). The old startup trio
  (_gather_state/_state_failed/_apply_state) was dead and is deleted; loading is lazy
  per step (ensure_packs/ensure_mods).
- custom_scan: scan_incremental (custom/ + custom/umo/, shared) + apply_scan(cl,
  result, model, active_name) -> (merged, note): flush before the same-pack homes
  merge; follow_path_blocks runs in the App shell after, only when merged.
  custom_summary(cl) and reset_cache(cl) are core; _run_custom_scan/_scan_drain
  stay GTK/thread/queue shells. The "New:" note suffix reads screen state in App.
- state.CustomState.flush(): merges known/cache into state.json (pending survives);
  off-flags go to custom-off/<pack>.json via set_active_pack(name). known/cache stay
  shared (custom/ is pack-independent); the disable preference is per-pack. Legacy
  shared disabled_* seed expanded-vanilla once, then leave state.json. pipeline and
  app scope cl to the active pack; prune/ensure never touch off.
  The TOML is read live via customizations.read_toml() every time.
- freshness: rebuild-debt.json keyed by pack; Freshness/tracker()/mark_many().

## Gotchas that cost us time (do not repeat)
- Passing the MODS dir as analyze() root marks every rule needs_prefix; the root
  must be the pack dir.
- A removeData rule written as an absolute path normalizes to "home/..." and can
  never match relative covering keys -> false "missing". Fixed by relpath in
  analyze; data_relocate may still emit absolute paths, which analyze tolerates.
- Whole-file strip_inserts deleted every pack's inserts and re-appended only the
  active one's at EOF, binding them to the last list. Now span-scoped.
- toml_edit.set_removes(path, ..., list_name) edits only the matching pack's span
  (appends a block when absent); commit_pending passes model name, rule_migration.apply
  passes list_name and collect_removes(doc, list_name). Without list_name the first
  block is edited (legacy single-pack). Whole-file write_array always hit block #1.
- Insert anchors must not intersect removeData: rules are pack-relative fragments
  while sorted entries are absolute, so pipeline.data_absent relativizes against the
  pack root before Removed.data_hit. anchors.get_anchor then skips removed targets
  and walks to the nearest surviving neighbor (backward→after, forward→before) in
  sorted_data/sorted_plugins (MOMW Seeds + MLOX order). read_removed(path, list_name)
  scopes to one pack. MergeDialog renders the sim (cfg/baseline base order + inserts);
  seeds supplement mlox rules, they do not replace the baseline order. Removed entries
  stay visible (OFF); relocated [NearEnd] entries sit in removeData/removeContent AND in
  the insert groups, so MergeDialog excludes inserted items from OFF labeling (active at tail).
- Diagnostics must not call baseline.capture (it writes); use baseline.load.
- current_list() is the persisted UI selection, not derived from cfg; after a
  pack switch the two diverge until Refresh & Rebuild. session.PackSession owns
  every active_list write; app._require_sync() gates Apply/Adapt/Sort on the
  live verdict (session.evaluate_sync, shared with scripts/check_switch.py).

## GUI conventions
- GTK3 (show_all/pack_start/set_border_width exist). gi versions pinned first.
- ModsScreen = ModsView(ModsState) mixin composition: mods_state.py owns constants
  + node/row state + data builders; mods_view.py owns page builders/filters/renderers;
  mods_dialogs.py holds MergeDialog + DropCellRenderer; mods.py keeps handlers,
  pending tab, staged edits, sort. Mixins declare bare attribute annotations only.
- RuleAdaptDialog: flat ListStore, one 18 px marker slot serves group arrows and
  entry action glyphs so text aligns; group rows bold; fixed 607x(table 268).
- StrikeCellRenderer (gui/strike.py) owns do_render; markup is NOT interpreted;
  set .lines / .strike_first / .bold. Hairline snapped to half pixel.
- Rejected designs: third Reason column; native TreeStore expanders (indent);
  blank-line subgroup spacing; per-field tally line under the heading.

## Packaging
- .deb installs a private tree at /usr/lib/momw-custom-integrator/ plus a
  /usr/bin/momw-gui wrapper and a .desktop entry. Rationale: the repo has two
  top-level packages and `gui` is too generic for site-packages; a private app
  dir avoids rewriting ~150 imports.
- packaging/build-deb.sh stages gui/, momw_integrator/, scripts/ and docs (minus
  the personal playbook), normalizes modes to 0644/0755 (the builder umask leaves
  group-writable bits), and fails the build if the builder's $HOME appears in any
  staged file.
- Depends: python3(>=3.12), python3-gi, python3-gi-cairo, python3-cairo,
  gir1.2-gtk-3.0, gir1.2-pango-1.0, libglib2.0-bin. python3-gi does NOT pull
  python3-gi-cairo; without the bridge GTK cannot hand cairo contexts to
  do_render. libglib2.0-bin supplies `gio trash` (commands.remove_command).
- packaging/check-deps.py maps non-stdlib imports to owning Debian packages and
  fails on an undeclared one. Typelib and bridge deps are listed manually because
  no import scan can find them.
- External MOMW tools are NOT bundled. The Tools Pack ships compiled amd64 AND
  arm64 binaries side by side (momw-configurator-linux-<arch>; umo is ~203 MB).
  A .deb imposes no exec restriction: paths come from settings tools_pack.
- Tools Pack version.txt lists tool versions offline (pack 1.58, configurator
  1.28, umo 0.11.4) - cheaper than the GitLab query cached in momw_api.json.
- Rule dir fallbacks are app-owned (APP_STATE_DIR/rules|order); authoritative
  paths are settings mlox_dir/order_dir. rules_updater resolves destinations via
  rule_paths, so downloads and reads always agree.
- build/ and backups/ are gitignored: use `git grep`, never `grep -rn`, or staged
  copies of live files pollute every search.

## Startup performance
- Flatpak cold start is I/O bound, not sandbox overhead: bare Gtk.Window probe
  (no app imports) cost gi 3.65s / show_all 0.75s cold vs 0.11s / 0.01s warm -
  30x. Warm sandbox is FASTER than the host, whose GTK stays hot via Cinnamon
  while runtime libs are evicted between launches on 8 GB RAM + HDD.
- Do not optimize gui/ for Flatpak startup: 83% of the apparent cost sat inside
  win.show_all() and vanished once the page cache was warm.
- cProfile charges C-library time to the calling Python frame's tottime, so it
  hid the real cost and inflated App.__init__ to 6.3s. Use scripts/profile_lines.py
  (wall-clock line sampler, stops at first idle) and scripts/probe_gtk_cost.py
  (bare-window baseline) instead; scripts/profile_startup.py for import timing.
- Ruled out by measurement: fontconfig cache (263 families in 0.00s), theme CSS,
  icon lookup (faster in sandbox), discovery, TOML reads, GitLab network.
- GTK_THEME/GSETTINGS_BACKEND probes are meaningless on a warm cache; under X11
  the theme comes from XSETTINGS, so GTK_THEME does not change gtk-theme-name.

## Known debt (guessed / superseded code — verify, then remove or adapt)
- pipeline data_relocate still emits ABSOLUTE removeData paths. analyze tolerates
  them (relpath against root) but the TOML convention is pack-relative; normalize
  at write time instead of relying on the tolerance.
- toml_writer._infer_list is a fallback superseded by pipeline.target_list();
  keep only as safety and cover with a test, or drop once target_list is proven.
- plugin_follow vs blacklist: possible overlapping logic flagged earlier; check
  for duplication before adding more follow rules.
- follow_path_blocks / refuse_follow / drop_pending_entries were patched blind;
  re-read them against the current model fields before trusting them.
- baseline keeps the legacy shared BASELINE_FILE as a fallback; per-pack files are
  authoritative. Drop the fallback once every pack has a per-pack snapshot.
- legacy shared base-plugin-homes.json is a relic: per-pack stores superseded it
  and nothing reads it; delete the file manually once packs have their own stores.
- _custom_scanned is write-only (set in several places, never read); drop it.
- atomic tmp+replace is duplicated across seven modules; extract a shared writer.
- - tools.py picks a tool by static candidate order (amd64 first) while the Tools
  Pack ships amd64 and arm64 side by side: on arm64 the amd64 binary can win.
  gocoverify/lumenaire/validator/delta_plugin have no arm64 candidate at all, and
  commands.py:32 falls back to an amd64-only name. has_tool() only checks that a
  path is set, so a wrong-arch pick fails at runtime instead of reporting clearly.
- The Tools Pack ships version.txt (pack 1.58, configurator 1.28, umo 0.11.4).
  Reading it is offline and cheaper than the GitLab tag query in momw_api.json;
  consider it the primary version source.
Rejected UI ideas that must not reappear: Reason column, native TreeStore
  expanders, blank-line subgroup spacing, per-field tally line.
