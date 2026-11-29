# AGENTS.md — momw-custom-integrator

Python 3.12 + GTK3 (PyGObject) desktop app managing Modding-OpenMW pack
customizations. Linux Mint, X11. Talk to the user in Russian; write all code,
comments, commit messages and CLI docs in English.

## Layout

```
gui/app.py           main window; current_list() = settings["active_list"]
gui/screens/         dialogs; rule_migration.py = RuleAdaptDialog;
                     mods.py = handlers + mods_state/mods_view mixins + mods_dialogs
gui/strike.py        StrikeCellRenderer: hairline strike shared by dialogs
momw_integrator/     core: pipeline, toml_writer, customizations, baseline,
                     rule_migration, plugin_follow, freshness, state, session,
                     rule_coverage, pending_rules, model, commands, terminal,
                     discovery, custom_scan
momw_integrator/rule_paths.py  live rule dirs and file names; settings first
momw_integrator/sandbox.py     host-spawn shim; the only way to start a process
momw_integrator/__main__.py  GUI entry point: python3 -m momw_integrator
tools/               read-only diagnostics + snapshot_state.py (tracked)
scratch/             local-only profilers; gitignored, never shipped
packaging/           build-deb.sh, check-deps.py, Flatpak manifest
docs/PROJECT_NOTES.md  durable architecture facts; read before core changes
goals/               local AI-agent briefs; gitignored, never shipped
```

## Hard invariants

- removeData/removeContent rules are PACK-relative fragments. analyze() root is
  the pack dir (.../mwmods/<pack>), never the mods dir.
- momw-customizations.toml: one [[Customizations]] block per listName;
  .insert/.replace/.append sub-tables bind to the nearest preceding plain
  heading. Edit only the active pack's text span; never regenerate the file.
- Uninstalled pack => skip its rules. analyze/analyze_content return [] on empty
  base data; never propose deleting rules for a pack not on disk.
- Replace readers are pack-scoped with a MANDATORY pack argument:
  load_replace_map(list_name), pairs_from_doc(doc, list_name); every
  read_removed call site passes the pack. One pack source: target_list()
  (current_list() in the GUI), cfg fallback only. Gate: check_doc_scope.py.
- UI intent (settings active_list) and cfg reality (pipeline.active_pack) must
  agree before edits/writes; PackSession.select() is the only active_list
  writer, app._require_sync() gates mutations (session.evaluate_sync).
- Per-pack state lives in subdirs: baseline/<pack>.json,
  auto-off-plugins/<pack>.json, plugin-follow-optout/<pack>.json,
  base-plugin-homes/<pack>.json, custom-off/<pack>.json (disable preference).
  settings.json / momw_api.json are shared; state.json holds shared known/cache,
  custom off-flags are per-pack (CustomState.set_active_pack).
- Rule directories come from rule_paths.mlox_dir()/order_dir(), never from a
  config constant: settings are authoritative, config holds fallbacks only.
- mlox rules are per-pack: EVERY non-data mlox_*.txt and mlox_*.d.txt in
  mlox_dir/<pack>/ is individual to that pack; base/user stay shared in the
  root. Reads create nothing; only ensure_pack_rules() seeds empty files, and
  it never overwrites. [NearEnd] = absolute end for all individual files;
  base/user keep the standard biasing meaning.
- Rule-file order persists as per-pack sections in the SHARED order_dir YAMLs
  (order_store managed block; base/user under @shared). No order_dir/<pack>/,
  no settings mlox_order. rule_paths is the single name/order source; totals()
  feeds the paths "Found" note and the rule order tab counters.
- Rule order dialog: flat ListStore, base/user first (swap only with each
  other), one fold group per installed pack; header arrow+bold name, one-line
  file rows, states in tooltips, continuous numbering, fixed 110 px table;
  headers not selectable; Up/Down within a group by (pack, name). Fold state on
  the block, never settings. Gate: check_order_dialog.py.
- Every external process goes through sandbox.host_command(). A bare
  subprocess.Popen works in the .deb and silently fails inside Flatpak.
- No personal identifiers and no absolute home paths in tracked files or in
  built packages. The Maintainer field legitimately carries a name and address;
  paths do not.

## Working rules

- Read the exact function body before patching; never guess APIs or variable
  names. Anchor replacements on verbatim source and ast.parse() the result.
- Repo files: git is the backup. Commit a checkpoint before a risky change;
  undo with `git restore <path>`, never with a file copy.
- Out-of-repo state: run `python3 tools/snapshot_state.py` before writing
  ~/.config. It also snapshots mlox_dir/order_dir when they live outside the
  repo, so rule files keep a backup git cannot give them. Diagnostics stay
  read-only (baseline.load, never capture).
- Verify with tools/ after every core change.
- Deliver complete files, not fragments; the user applies them by hand.
- GTK3 only. Pin gi.require_version Gtk/Gdk "3.0", Pango "1.0", PangoCairo "1.0"
  before imports.

## Verify

```
python3 tools/audit_lists.py              # TOML blocks + state scoping
python3 tools/survey_packs.py             # per-pack installed/baseline/rules
python3 tools/diagnose_rule.py --sweep    # exit 1 on a false "missing"
python3 tools/check_switch.py             # selection vs cfg verdict
python3 tools/check_session.py            # PackSession verdicts (read-only)
python3 packaging/check-deps.py             # every runtime dep declared
./packaging/build-deb.sh 0.1.0              # deb build + home-path leak gate
```

Flatpak build (do not measure startup right after it, see PROJECT_NOTES):

```
flatpak-builder --user --force-clean --install build/flatpak \
  packaging/io.github.ktim816.MomwCustomIntegrator.yml
```

## UI taste

Dialogs keep a fixed footprint (RuleAdaptDialog: 607 px wide, table 268 px).
Two equal columns Entry/Becomes; no Reason column (rejected). Removals get the
hairline strike from gui/strike.py plus a cairo glyph; groups get disclosure
arrows in the same 18 px slot. Full paths and reasons live in tooltips.

### Dialog contract (brief 11)

RebuildPromptDialog (gui/screens/mods_dialogs.py): transient_for=main window,
modal=True, destroy_with_parent=True; fixed 420x260 (resizable=False, owner
decision brief 11), CENTER_ON_PARENT; content border 8 px, spacing 4 px, 8 px empty gap above the
button row (tight padding keeps the content min-height under the default, which
GTK otherwise clamps up to the wrapped body's minimum); resizable=False sizes to
the content NATURAL request, so the body caps max_width_chars and the dialog
pins set_size_request(420,260) before show_all; both buttons carry icons
(always-show-image), primary suggested-action;
Escape/X = Later (owes the rebuild debt). Parent dimming is the WM's
attach-modal-dialogs (Muffin), visible only while a SINGLE modal is open.

Modal chain: Apply -> reload settles -> Adapt (RuleAdaptDialog.run) if needed ->
on return + destroy, Rebuild Config? via GLib.idle_add. Never two nested run().
app.run_after_migration defers the prompt while a reload is in flight and runs
it synchronously otherwise (keeps the stubbed-reload gate path synchronous).

## Code health

Much of this codebase was patched incrementally without full context; assume
nothing. Read a function before extending it. Dead or superseded code is listed
in docs/PROJECT_NOTES.md under "Known debt"; remove or adapt it, do not build on
it. Never keep a second copy of a list or constant that another module owns:
pass it in (RULE_SOURCES and a duplicate TERMINALS list both had to be removed).

## Context economy

- Locate with grep, then read ONE narrow span (sed -n 'a,bp'). Never re-read a
  file already read in this session; /context detail flags duplicate reads.
- gui/app.py is large: read only the target function, never the whole file.
  If several edits touch it, gather all needed spans in a single pass.
- Prefer a targeted diagnostic over a full audit; pipe long output through tail.
- Keep tool output small: --dump / --sweep / head / tail instead of full listings.
- Use `git grep`, not `grep -rn`: build/, backups/ and .flatpak-builder/ hold
  stale copies of live files and pollute every search.
- git grep sees TRACKED files only. On an untracked file it returns nothing, so
  a `|| echo clean` gate passes vacuously. Use plain grep for untracked files.
- `cmd | head` makes the exit status come from head, so `|| echo` never fires.
  Test the condition directly when the result matters.

## Git workflow

Trunk-based: `main` is always working. One task = one short-lived branch
`task/<slug>` (or `fix/`, `chore/`), a few atomic commits, merged back to `main`
in the same session. No `develop`, no release branches: Git Flow's ceremony buys
nothing for a solo repo with continuous small changes.

Conventional Commits: `feat:`, `fix:`, `refactor:`, `chore:`, `docs:`, `test:`.
The body names the verify command that passed.

- Checkpoint before a risky multi-file change: commit the working state first, so
  undo is `git restore <path>`, never a file copy.
- Never create `.bak`, `.orig`, `.old` copies inside the repo. Git is the backup.
- Experiments: `git stash push -m "<why>"`, not duplicated files.
- Review with `git diff --stat`, then `git diff <path>`. Do not re-read whole
  files to see what changed.
- Commit only after the relevant verify script passes. No commit on a red check.
- One logical change per commit; never mix a refactor with a feature.
- Out-of-repo state is NOT in git: snapshot it with `tools/snapshot_state.py`.
  Never `git add` paths under ~/.config.
- Local-only files stay untracked and out of packages: docs/AGENT_PLAYBOOK.md,
  goals/, scratch/, build/, backups/, .flatpak-builder/, pyrightconfig.json.

Forbidden without explicit user approval:
`git push`, `git reset --hard`, `git clean -fd`, `git checkout .`,
`git rebase` on shared history, `git commit --amend` on a pushed commit.
