# Project notes — distilled, durable facts

Read on demand. AGENTS.md carries the short contract; this file carries detail.

## Environment

- Mods root: ~/Modding/mwmods (resolved from settings.json mods_dir)
- Packs: expanded-vanilla AND i-heart-vanilla are both installed with per-pack
  baselines (survey_packs: installed=True baseline=True for each). The selected
  pack is settings active_list, not a fixed one. umo/ and custom/ hold user mods,
  shared across packs.
- TOML: ~/.config/openmw/momw-customizations.toml
- App state: ~/.config/momw-custom-integrator/
- MOMW Tools Pack: ~/Modding/momw-tools-pack-linux (settings tools_pack)

## Core module map

pipeline.run(): collect_lists() -> active_pack(cfg) gives the pack the CURRENT
cfg describes; target_list() reads settings active_list (the intended pack).
build_toml(..., list_name=target_list() or cfg_pack).

toml_writer: _blocks(text) yields (listName, start, end) spans per plain
[[Customizations]]; strip_inserts/_merge_removals/build_toml accept list_name
and edit only that span; _infer_list falls back to insert-path pack names.

customizations.collect_removes(doc, list_name=None): filters by pack when given.

customizations.load_replace_map(list_name) and replacements.pairs_from_doc(doc,
list_name): the pack argument is MANDATORY (brief 14); only that block's .replace
tables are read. pipeline.run resolves rule_pack once (target_list() or
active_pack(cfg)[0]) and feeds load_replace_map and both read_removed call sites;
ensure_mods passes current_list(). tools/check_doc_scope.py gates the scope.

rule_migration.analyze(rules, base_paths, root): covering-key match of
normalized relative fragments; guards return [] when base_paths empty.
Absolute rules are relpath'd against root first. survey_packs(doc, mods_dir)
reports installed/baseline/actionable per pack, skipping uninstalled ones.

rule_paths: mlox_dir()/order_dir() read settings first and fall back to config.
File names and ordering live here (MY_RULES_NAME, SEED_NAMES, DEFAULT_ORDER),
not in config. LEGACY_DATA_MAP renames mlox_data_path_rules.txt to
mlox_data_path.d.txt once per directory on first access.
Scope (brief 13): mlox_base.txt / mlox_user.txt are shared and stay in the
mlox_dir root; mlox_my_rules.txt and EVERY mlox_*.d.txt resolve from
mlox_dir/<pack>/ when pack= is passed. pipeline.run resolves rules for
target_list() or the cfg pack, the same single source the writer uses.
Reads never create a dir or file. ensure_pack_rules(pack) is the only write
side: empty seeds, existing files never overwritten or truncated. Triggers:
PackSession.select(), a successful install/update job (_after_umo) and catalog
refresh (_catalog_done, installed + selected packs only). rules_updater
destinations stay shared; order_dir YAMLs stay shared. The root legacy
mlox_my_rules.txt is left on disk untouched - the owner moves it into the
pack dir by hand, no migration code. Gate: tools/check_rule_scope.py.
Brief 15: discover(pack) returns EVERY non-data mlox_*.txt in the pack dir as
individual (not just my_rules); ordered_names keeps shared base/user first and
orders individuals from a per-pack section. Per-pack rule-file order lives in
the SHARED order_dir YAMLs as a managed block (order_store, BEGIN/END
pack_rule_order markers, pack -> list); base/user order under reserved @shared.
Seed entries are never rewritten; no order_dir/<pack>/ dirs. settings
mlox_order/mlox_data_order keys removed. totals(mlox, packs) = shared + all
packs, used by the paths "Found" note and matching the dialog tab counters.
[NearEnd] absolute end applies to ALL individual mlox files (parse_mlox_rules
classifies by SHARED_RULE_NAMES); base/user keep the standard biasing meaning.
Gate: tools/check_order_dialog.py.

Rule order dialog (gui/screens/rule_order.py, brief 15 final model): flat
ListStore, shared base/user first (swappable only with each other), one
fold/unfold group per installed pack (app.packs .installed); header = arrow in
the 18 px StrikeCellRenderer slot + bold pack name on a grey band, no counters;
file rows one line, states in tooltips; continuous numbering; # column autosize
centred (renderer .center); headers not selectable; Up/Down within a group by
(pack, name), insensitive at boundaries/headers; table height fixed (110 px) so
fold never resizes the window; no path footer. Fold state on the block, not
settings. Save writes order_store sections. Renderer also gained .bold_to /
.italic_from for per-line weight/style.

baseline: per-pack files baseline/<pack>.json; load(pack) falls back to the
legacy shared file only when it belongs to that pack; capture writes per-pack.

plugin_follow: set_active_list(name) scopes auto/optout registries to
<dir>/<pack>.json; tags stay "kind:plugin" (no list in the tag itself).
refuse_follow + follow_path_blocks(m, pending, enable, paths_changed) live here;
the latter returns (count, touched), save_auto/save_optout are unconditional.
App delegate keeps kind/model/homes guards BEFORE pending_edits() (scoping order),
then _refresh_effective + patch_pending under `patch`.

session: PackSession.select()/clear() are the only active_list writers; they
save settings at once and scope plugin_follow eagerly. evaluate_sync(selected,
cfg_data) is the shared verdict: pack_from_cfg (dominant cfg prefix) vs the
selection, TOML-first only as vanilla fallback.

rule_coverage: Caches dataclass + isdir/base_rel_keys/base_rule_index/
plugin_locations/rule_report; App keeps thin delegates over self._caches.
invalidate() preserves plugin_raw (rebuilt by plugin_locations, not invalidate).

pending_rules: rel_key/rule_ancestors/expand_for_enable/collapse_for_disable/
pack_fingerprint/refresh_effective/custom_enabled. App delegates keep the model
guards: _refresh_effective guards BEFORE pending_edits() (follow scoping side effect).

model: base_paths_for (baseline first, cfg prefix fallback) + homes_from_cache
(custom cache + per-pack base-plugin-homes read) + build_model (assembles the
17-key model dict; ensure() is memory-only, plugin_homes reused by reference).
App._build_model delegate owns the GUI tail (_sync_actions + mods.load/refresh_pending).

blacklist.scan_plugin_homes(pack=...): per-pack base-plugin-homes/<pack>.json,
atomic tmp+replace; pack=None is memory-only. The ensure_mods worker scans the
pack's base paths at step-3 load (scan_pack payload), so homes are pack-correct
before _build_model; custom/ scan stays shared in state.json custom_cache.
_build_model skips other known packs' cfg paths and reuses homes only for the
same pack name.

commands: pure terminal command/path builders (umo_command, configurator_command,
cfg_file, artifact_stamp, pack_root, has_tool, remove_command); App keeps delegates.
Commands are built as "./<tool>" and run with cwd set to the tools directory.

sandbox: the ONLY way to start an external process. host_command(argv, cwd, env,
watch) returns argv unchanged on the host and flatpak-spawn --host
--directory=... --env=... inside Flatpak. watch=True for cancellable jobs
(killing the spawn alone leaves the host process running and writing openmw.cfg),
False for a detached terminal window that must outlive the GUI. host_run_dir()
is a host-visible dir under APP_STATE_DIR/run for terminal scripts, because the
sandbox /tmp is private. host_terminal(candidates) detects the emulator on the
host and takes terminal.TERMINALS so both paths pick the same one. Detection is
needed because host /usr/bin is invisible through --filesystem=home.
runner.py also resolves a relative tool name against the job cwd, which
shutil.which never searched: that was a latent exit 127 on the host too.
PATH is never forwarded across the boundary: /app/bin does not exist on the host.

terminal.classify_outcome(title, code, error, artifact_changed, partial_ok, verdict)
is the job decision ladder; _run_terminal computes lazy partial/verdict then maps
ok/warn->on_ok, cancelled/fail->refresh_all. Narrow validator tolerance (brief
08B): a non-zero exit is ok only when the log verdict (run_log.configurator_ok:
load-order line + at most an OpenMW-Validator finding, no CFG_FATALS) AND the
openmw.cfg artifact actually changed (commands.cfg_file + artifact_stamp, passed
as artifact= by both configurator runs). A changed artifact with an empty verdict
stays fail, never warn - the tooling runs after the cfg write, so delta_plugin /
Lumenaire / iniimporter / navmeshtool / gocoverify failures are not masked. The
verdict text stays in the run report. Gate: tools/check_outcome_ladder.py.
_check reads only the exit.code
status file and never inspects self._proc, so a terminal client that exits
immediately (gnome-terminal is a client of gnome-terminal-server) cannot end the
job. _finish calls _cleanup(code == 0): the script is kept on failure because
bash may still be reading it.

discovery: packs_from_catalog(mods_dir, custom_packs) + apply_catalog(packs) +
configured_packs(packs, cfg_data, mods_dir, active, existing). The old startup trio
(_gather_state/_state_failed/_apply_state) was dead and is deleted; loading is lazy
per step (ensure_packs/ensure_mods).

custom_scan: scan_incremental (custom/ + custom/umo/, shared) + apply_scan(cl,
result, model, active_name) -> (merged, note): flush before the same-pack homes
merge; follow_path_blocks runs in the App shell after, only when merged.
custom_summary(cl) and reset_cache(cl) are core; _run_custom_scan/_scan_drain
stay GTK/thread/queue shells. The "New:" note suffix reads screen state in App.

state.CustomState.flush(): merges known/cache into state.json (pending survives);
off-flags go to custom-off/<pack>.json via set_active_pack(name). known/cache stay
shared (custom/ is pack-independent); the disable preference is per-pack. Legacy
shared disabled_* seed expanded-vanilla once, then leave state.json. pipeline and
app scope cl to the active pack; prune/ensure never touch off.
The TOML is read live via customizations.read_toml() every time.

freshness: rebuild-debt.json keyed by pack; Freshness/tracker()/mark_many().

## Gotchas that cost us time (do not repeat)

- Passing the MODS dir as analyze() root marks every rule needs_prefix; the root
  must be the pack dir.
- A removeData rule written as an absolute path normalizes to "home/..." and can
  never match relative covering keys -> false "missing". Fixed by relpath in
  analyze; brief 12 relativizes generated removeData at write time (pre-existing
  absolute own-pack entries remain until rewritten).
- Whole-file strip_inserts deleted every pack's inserts and re-appended only the
  active one's at EOF, binding them to the last list. Now span-scoped.
- toml_edit.set_removes(path, ..., list_name) edits only the matching pack's span
  (appends a block when absent); commit_pending passes model name, rule_migration.apply
  passes list_name and collect_removes(doc, list_name). Without list_name the first
  block is edited (legacy single-pack). Whole-file write_array always hit block #1.
- Insert anchors must not intersect removeData: rules are pack-relative fragments
  while sorted entries are absolute, so pipeline.data_absent relativizes against the
  pack root before Removed.data_hit. anchors.get_anchor then skips removed targets
  and walks to the nearest surviving neighbor (backward->after, forward->before) in
  sorted_data/sorted_plugins (MOMW Seeds + MLOX order). read_removed(path, list_name)
  scopes to one pack. MergeDialog renders the sim (cfg/baseline base order + inserts);
  seeds supplement mlox rules, they do not replace the baseline order. Removed entries
  stay visible (OFF); relocated [NearEnd] entries sit in removeData/removeContent AND in
  the insert groups, so MergeDialog excludes inserted items from OFF labeling (active at tail).
- Diagnostics must not call baseline.capture (it writes); use baseline.load.
- current_list() is the persisted UI selection, not derived from cfg; after a
  pack switch the two diverge until Refresh Config. session.PackSession owns
  every active_list write; app._require_sync() gates Apply/Adapt/Sort on the
  live verdict (session.evaluate_sync, shared with tools/check_switch.py).
- Refresh Config / Rebuild Config split (briefs 03+06, owner decisions):
  Refresh Config is ONE configurator run with --no-customizations, confirmed
  in a modal where the flag is pinned on (insensitive switch). On a clean ok
  its on_ok captures the baseline, promotes the card MRU (settings.mark_built),
  owes the rebuild debt (freshness.owe: pending record, empty delta,
  attempted=True) and moves to step 3; a warn stays on step 2 with its warning
  and owes nothing. Rebuild Config is the full run; its on_ok settles the debt
  (freshness.acknowledge) and does NOT promote the card. evaluate_sync stays
  identity-based: sync and debt are separate axes. The active pack's card shows
  a Rebuild needed chip while any debt record stands; that chip is the ONLY
  owed-rebuild signal - brief 08A removed the step 3 button accent (the
  ensure_debt_style CSS / rebuild-owed class and mods.refresh_debt_highlight).
  After Apply changes from the Sort dry-run, brief 08C opens a
  RebuildPromptDialog (mods_dialogs.py): consent calls the same
  app.run_configurator as the step 3 button (identical flags modal, argv,
  outcome, debt settlement); Later/Escape/close postpone and owe the debt so
  the chip reminds. Brief 09 gave it a real body (four facts: TOML rewritten,
  cfg still previous order, Rebuild runs without --no-customizations
  regenerating cfg + merged plugin, run can be long, Later keeps the chip);
  both buttons via widgets.button with icons and the suggested-action class,
  decorate_dialog + local always-show-image (decorate deliberately leaves
  visibility to gtk-button-images), can_default so Escape works, and show_all()
  in the constructor because Dialog.run()/add_action_widget do not show the
  widgets (without it the modal opened as an empty title bar). Final owner-
  accepted shape: default 420x270, resizable, CENTER_ON_PARENT, 12 px border,
  a 12 px empty gap (expanding filler carries height) between text and buttons,
  no large content icon; accepted by eye via scratch/harness_rebuild_prompt.py
  PNG (the harness must NOT pre-show_all, which masks the hidden-widget bug).
  Brief 10 (owner consent) dropped the 08C identical-text guard: an idempotent
  Sort still prompts, because openmw.cfg may be stale even when the TOML did
  not change; cancel and a bare dry-run never prompt; a _rebuild_prompt_open
  guard prevents stacked windows. Owner decisions: trigger is the Sort Apply
  only (not Pending Accept); decline marks the debt; any Apply prompts.
  Gates: tools/check_config_argv.py (also asserts the prompt argv equals the
  button argv byte-for-byte), tools/check_refresh_debt.py (record terminal
  jobs, never launch; debt file redirected to a temp dir).
  Brief 11 serialized the Apply modal chain: _show_merge no longer calls
  _prompt_rebuild synchronously; it hands it to app.run_after_migration, which
  defers while a reload is in flight (_after_migration) and runs it synchronously
  otherwise. _mods_ready/_mods_failed call _settle_migration, which runs
  maybe_offer_migration (Adapt's own run()+destroy) and only then opens the
  prompt via GLib.idle_add, so two modals never nest. RebuildPromptDialog gained
  destroy_with_parent=True; parent dimming is Muffin attach-modal-dialogs and
  shows only with a single modal open. set_default_size below the wrapped body's
  min-height is clamped up, so brief 11 acceptance trimmed padding (border 8,
  spacing 4, gap 8) to bring the min under a 420x260 default; text unchanged and
  the window fixed (resizable=False) by owner decision. resizable=False ignores
  set_default_size and uses the content natural request (body natural width 510
  made it 526 wide), so the body caps max_width_chars(46) and the dialog pins
  set_size_request(420,260) before show_all; harness 09 asserts the real
  allocation, not just the default.
  Eye-accepted via scratch/harness_modal_chain.py (before_stack vs
  after_adapt/after_rebuild PNGs).
- Brief 12 cross-pack contamination: base_paths_for fell back to mods_dir as root
  (prefix matched every pack) and collect_lists resolved the base by the FIRST TOML
  block while writing under target_list(), so a sort of i-heart-vanilla borrowed
  expanded-vanilla cfg/baseline paths (80 foreign refs + 4 false removeContent).
  Fix: base_paths_for returns empty base when the pack is absent and guards output
  ownership; collect_lists resolves by target_list() through it and counts only
  common dirs as custom; baseline.capture refuses on cfg/pack mismatch
  (session.evaluate_sync), app says so in UI. Live IHV span cleaned by rebuilding
  its insert section from a fresh post-fix sort and dropping non-baseline removals
  (span-scoped, never whole-file). Gate tools/check_cross_pack.py (tomllib, three
  path classes + false-removal rule, synthetic absent-pack case red before fix).
- A constant that no live module reads is dead even when it looks authoritative.
  config.RULE_SOURCES duplicated what rules_updater builds from GITLAB_DATA via
  rule_paths; GITLAB_DATA itself is live. Gate deletions on a consumer search
  first: that gate caught GITLAB_DATA before it was wrongly removed.

## GUI conventions

GTK3 (show_all/pack_start/set_border_width exist). gi versions pinned first.
ModsScreen = ModsView(ModsState) mixin composition: mods_state.py owns constants
node/row state + data builders; mods_view.py owns page builders/filters/renderers;
mods_dialogs.py holds MergeDialog + RebuildPromptDialog + DropCellRenderer;
mods.py keeps handlers,
pending tab, staged edits, sort. Mixins declare bare attribute annotations only.
RuleAdaptDialog: flat ListStore, one 18 px marker slot serves group arrows and
entry action glyphs so text aligns; group rows bold; fixed 607x(table 268).
StrikeCellRenderer (gui/strike.py) owns do_render; markup is NOT interpreted;
set .lines / .strike_first / .bold / .italic. Hairline snapped to half pixel.
Mods screen name/state columns render through StrikeCellRenderer: group names
bold, group counts italic, per-row via _name_state/_state_state. New/Existing
groups fold through a fixed 18 px marker slot drawn INSIDE StrikeCellRenderer
(.marker/.marker_slot; arrows and MARKER_WIDTH shared with rule_migration,
never copied); folder arrows share the slot and native tree expanders are off
on the mods trees (they left an unpainted strip left of the group band). The
On column packs a lines-empty StrikeCellRenderer filler so the band covers it
while the toggle is hidden. do_render skips the band under SELECTED/PRELIGHT:
the TreeView paints those states across the whole row, and a per-cell band
would leave them visible only in strips (brief 07). Group and element text
share one x. Fold state: ModsScreen.collapsed_groups, keyed (tab, group),
default expanded, deliberately not persisted. Gate: tools/check_mods_fold.py;
painting is accepted by eye via scratch/harness_paint.py (all row states in
one window, PNG via Gdk.pixbuf_get_from_window), never by a model-state check.
Rejected designs: third Reason column; native TreeStore expanders (indent);
blank-line subgroup spacing; per-field tally line under the heading.
Startup auto-update check: App.__init__ schedules _auto_update_check via
GLib.idle_add, once per session (_auto_checked). It reuses _refresh_catalog_async
with auto=True: cache-first (no forced() block), tools.pack_versions() reads the
Tools Pack version.txt offline first, network only on cache absence. Failure is
silent: a dim header note, never fail_load over shown content. Manual Check for
updates keeps force=True; _catalog_busy blocks parallel jobs. Regression gate:
tools/check_auto_update.py (synthetic cache, stubbed network, needs X display).

## Packaging

- .deb installs a private tree at /usr/lib/momw-custom-integrator/ plus a
  /usr/bin/momw-gui wrapper and a .desktop entry. Rationale: the repo has two
  top-level packages and `gui` is too generic for site-packages; a private app
  dir avoids rewriting ~150 imports.
- packaging/build-deb.sh stages gui/, momw_integrator/, tools/ and docs (minus
  the personal playbook), normalizes modes to 0644/0755 (the builder umask leaves
  group-writable bits), and fails the build if the builder's $HOME appears in any
  staged file.
- Depends: python3(>=3.12), python3-gi, python3-gi-cairo, python3-cairo,
  gir1.2-gtk-3.0, gir1.2-pango-1.0, libglib2.0-bin. python3-gi does NOT pull
  python3-gi-cairo; without the bridge GTK cannot hand cairo contexts to
  do_render. libglib2.0-bin supplies `gio trash` (commands.remove_command).
- packaging/check-deps.py maps non-stdlib imports to owning Debian packages and
  fails on an undeclared one. Typelib and bridge deps are listed manually because
  no import scan can find them. The only non-stdlib imports are gi and cairo.
- External MOMW tools are NOT bundled. The Tools Pack ships compiled amd64 AND
  arm64 binaries side by side (momw-configurator-linux-<arch>; umo is ~203 MB).
  A .deb imposes no exec restriction: paths come from settings tools_pack.
  momw-configurator in the pack is a compiled binary, not the upstream .fish
  script, so `fish` is not a dependency of that path.
- Tools Pack version.txt lists tool versions offline (pack 1.58, configurator
  1.28, umo 0.11.4) - cheaper than the GitLab query cached in momw_api.json.
  tools.pack_versions() parses it; the auto-update check reads it first.
- Rule dir fallbacks are app-owned (APP_STATE_DIR/rules|order); authoritative
  paths are settings mlox_dir/order_dir. rules_updater resolves destinations via
  rule_paths, so downloads and reads always agree. A fallback must not guess the
  user's modding layout.
- tools/snapshot_state.py copies ~/.config/openmw, ~/.config/momw-custom-integrator
  and any mlox_dir/order_dir outside the repo into backups/state/<stamp>; keeps
  the newest 10; --tag/--list/--restore. It excludes run/ (terminal scripts and
  logs, not state).
- build/, backups/ and .flatpak-builder/ are gitignored: use `git grep`, never
  `grep -rn`, or staged copies of live files pollute every search.

## Flatpak

Manifest packaging/io.github.ktim816.MomwCustomIntegrator.yml. Runtime
org.gnome.Platform 51 (GTK 3.24.52, Python 3.14.9); GTK3, PyGObject and the cairo
bridge are all present, verified by gi.require_foreign("cairo"), so no extra
module is needed. The app-id namespace is a placeholder: change it before any
Flathub submission, it defines ~/.var/app/<id>.
Same private-tree layout as the .deb (/app/lib/momw-custom-integrator plus an
/app/bin/momw-gui wrapper), so gui never enters site-packages.
finish-args: --socket=fallback-x11, --share=ipc, --share=network,
--filesystem=home, --talk-name=org.freedesktop.Flatpak. Home covers the mods root
and ~/.config/openmw; a mods root outside home needs an explicit grant (Flatseal).
The talk-name exists solely for the host-spawn shim: removing the shim must
remove the permission in the same commit.
/app is read-only, so Python can never write .pyc there. The build ships
compileall --invalidation-mode unchecked-hash; a timestamp-based .pyc would be
invalidated every launch because ostree normalizes mtimes on checkout.
config.py reads Path.home()/".config" directly, ignoring XDG. That is why the
sandbox sees the REAL ~/.config/openmw and the same state as the .deb. Adding
XDG support would silently move Flatpak state into ~/.var/app and cut it off
from openmw.cfg: do it only with a decision about state isolation.
Build: flatpak-builder --user --force-clean --install build/flatpak <manifest>.
--force-clean rewrites the app files and evicts the page cache, so the next
launch is cold. Never measure startup right after a rebuild.
--install also pulls related refs (~900 MB of GL/VAAPI/locale/theme) AFTER the
build, which competes with the first launch for disk I/O.
The host leaks gtk-modules (xapp) via ~/.config/gtk-3.0/settings.ini, visible
through --filesystem=home; --env=GTK_MODULES= does not suppress that warning.
Runtimes may exist in both user and system scope; pass --user explicitly or
flatpak prompts. Do not run `flatpak uninstall --unused` before this app is
installed: nothing depends on Platform/Sdk yet and it would remove them.

## Startup performance

No WARM Flatpak penalty; the cold start is still slow and is NOT fixed. App
first-idle A/B, two consecutive runs each: host 0.93s / 0.37s, sandbox
0.88s / 0.47s. The second run of each pair is warm by construction, so this says
nothing about the cold launch users actually get.
UNMEASURED: everything between the desktop click and the first Python line -
flatpak itself, libostree metadata, bubblewrap setup, dbus-proxy. Every timer so
far started INSIDE Python. Measure with /usr/bin/time on a bare
`flatpak run --command=python3 <id> -c pass`, and check portal activation
(busctl get-property org.freedesktop.portal.Desktop ... Settings version).
Cold cost is page cache on 8 GB RAM + HDD, plus the first launch competing with
related-ref installation I/O. Bare Gtk.Window probe (scratch/probe_gtk_cost.py,
no app imports): cold gi 3.65s / show_all 0.75s vs warm 0.11s / 0.01s - 30x.
Do NOT optimize gui/ startup or make screens lazy: warm show_all is 0.21s.
83% of the apparent cost sat in win.show_all() and vanished once warm.
cProfile charges C-library time to the calling Python frame's tottime, which
inflated App.**init** to 6.3s. Use scratch/profile_lines.py (scratch/ is gitignored, local-only; wall-clock line
sampler, stops at first idle) and scratch/probe_gtk_cost.py instead;
scratch/profile_startup.py only for import timing. In a sampler, the frame from
sys._current_frames() IS the innermost one; f_back walks toward the caller.
Ruled out by measurement: fontconfig (263 families in 0.00s), theme CSS, icon
lookup (faster in the sandbox), discovery, TOML reads, GitLab network.
GTK_THEME/GSETTINGS_BACKEND probes prove nothing on a warm cache; under X11
the theme comes from XSETTINGS, so GTK_THEME does not change gtk-theme-name.
The .deb is the primary format for this hardware: warm first idle 0.37s.

## Known debt (guessed / superseded code — verify, then remove or adapt)

- pipeline data_relocate emitted ABSOLUTE removeData paths; brief 12 relativizes
  generated removals against the selected pack root at write time. Pre-existing
  absolute OWN-pack entries in live TOML are the remaining debt (legal, not
  cross-pack); they normalize only when rewritten.
- brief 12 edge (mitigated, not a blocker): select_pack's model-reset branch is
  skipped when self.model is None; if _mods_loaded is True the model rebuilds under
  the new name. The base_paths_for ownership guard + collect_lists selected-pack
  resolve cover it, so a stale/foreign base can no longer reach a write.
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
- tools.py picks a tool by static candidate order (amd64 first) while the Tools
  Pack ships amd64 and arm64 side by side: on arm64 the amd64 binary can win.
  gocoverify/lumenaire/validator/delta_plugin have no arm64 candidate at all, and
  commands.py:32 falls back to an amd64-only name. has_tool() only checks that a
  path is set, so a wrong-arch pick fails at runtime instead of reporting clearly.
- Failed terminal runs leak momw-term-* dirs under APP_STATE_DIR/run: the script
  is kept on failure on purpose and _cleanup only rmdir()s on success. /tmp used
  to be cleared at reboot, ~/.config is not. Prune stale dirs on startup.
- The .desktop entry is duplicated: printf in the Flatpak manifest and a heredoc
  in build-deb.sh. Extract one packaging/momw-gui.desktop that both builds copy.
- No app icon and no AppStream metainfo. Flathub requires metainfo, and without an
  icon the menu shows a placeholder. Metainfo needs <project_license>, blocked on
  the LICENSE choice (README still says "To be decided").
- GUI entry point is momw_integrator/__main__.py (python3 -m momw_integrator);
  both wrappers set PYTHONPATH to the private app dir, no sys.path hack.
  Diagnostics live in tools/ (tracked, referenced by Verify); profilers live in
  scratch/ (gitignored, local-only, not shipped); snapshot_state.py stays tracked
  in tools/. A fresh clone runs the Verify tools from tools/; scratch/ profilers
  are deliberately absent, so nothing tracked may depend on them.
- Delta Plugin gets SIGTERM during expanded-vanilla baseline generation (~22-28s,
  varying, so not a fixed timeout) while i-heart-vanilla succeeds. Reproduces from
  source too, so it is NOT packaging and NOT the host-spawn shim. SIGTERM is not
  the kernel OOM killer (that sends SIGKILL): suspect a userspace OOM daemon
  (earlyoom/nohang) or a configurator timeout. See goals/01-delta-plugin-sigterm.md.
- Custom plugins can carry two casings of one name (LogsonFire ships logs on Fire.esp
  in 00 Core and Logs on Fire.esp in the retexture patch): real distinct files on a
  case-sensitive filesystem. Brief 05 made custom_plugins pending exact (_key) so the
  two rows toggle independently; they used to collapse into one norm_key slot.
  pipeline.run still inserts both casings and check_duplicate_content reports them as
  a case-collision hint (distinct content lines, not the exact duplicate delta_plugin
  rejects). Whether both should load is a mod-packaging question, not an app bug; no
  canonical-casing dedup is wanted (it would hide a real file).
- A non-default --customization-files path still double-applies: the configurator
  auto-loads the OpenMW config dir's momw-customizations.toml regardless, so a chosen
  alternative TOML is applied alongside the default. Auto-discovery cannot be
  suppressed from the command line; brief 06 only omits the flag for the default path.
  If alternative TOML paths become a real workflow, the default must be emptied or the
  customizations moved out of the auto-discovered location.
- DEFECT (brief 14 audit): tools/diagnose_rule.py reads removeData from EVERY
  [[Customizations]] block (--sweep and the single-rule dump) but analyzes the
  rules against ONE pack's stored paths. A foreign pack's fragment can resolve
  by accident and keep the sweep green for the wrong reason, and every brief
  leans on this gate. Scope both reads to args.list; separate task, not yet fixed.
- load_replace_map (customizations.py) and pairs_from_doc (replacements.py) read
  the SAME .replace tables in the same ensure_mods worker: the first yields a
  normalized {dest: source} map for apply_replacements/MergeDialog, the second
  verbatim (source, dest) pairs for match_base/REPLACED marking. replacements.py
  distrusts the pre-normalized map's orientation on purpose. Both are pack-scoped
  since brief 14; consolidating them into one reader is a separate task.

Rejected UI ideas that must not reappear: Reason column, native TreeStore
expanders, blank-line subgroup spacing, per-field tally line.
