"""Step 3 - base/custom plugins and data paths, staged edits, dry-run sort.

Base tables tooltip only MOVED rows (the rule file that relocated them);
Custom rows carry no hover tooltip. The context menu offers Copy path and
Copy full path. States are
capitalized: Active, Disabled, Moved, Partly blocked, Replaced, Locked,
Pending, Missing on disk, Not found on disk, Orphan. A row carrying a
staged edit reads Pending and gets its own tint, so it is obvious which rows are
waiting on the Pending tab.

Performance notes:
  * a checkbox toggle patches only the rows whose state changed, via
    TreeRowReference - the store is never cleared, so nothing flickers;
  * a full render happens only when membership can change: search, state filter,
    sorting, or a model reload;
  * scroll position is re-applied on every adjustment change, before the draw;
  * removeData rules and removeContent names are normalized once per pass.
"""

import os
import subprocess
from functools import partial

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from gui.screens.mods_dialogs import MergeDialog, RebuildPromptDialog
from gui.screens.mods_state import (
    GROUP_BY_TITLE,
    KIND_TAB,
    L_ACT,
    L_BG,
    L_FG,
    L_HEADER,
    L_IDX,
    L_INCONS,
    L_NAME,
    L_ON,
    L_STATE,
    T_BG,
    T_FG,
    T_HEADER,
    T_INCONS,
    T_KEY,
    T_NAME,
    T_ON,
    T_STATE,
    TABS,
    scope_inputs,
)
from gui.screens.mods_view import ModsView
from gui.screens.packs import (
    VERSION_DEBT_TIP,
    openmw_block_tip,
    openmw_pending_tip,
    unknown_reason,
)
from gui.screens.rule_migration import MARKER_WIDTH
from gui.widgets import (
    MODS_LOADING_WIDTH,
    MODS_STATE_WIDTH,
    MODS_TAB_WIDTH,
    PENDING_TAB_WIDTH,
    button,
    dim,
    frame,
    hbox,
    menu_item,
    nav_pair,
    scrolled,
    spacer,
    step_tip,
    vbox,
)
from momw_integrator import sandbox, umo_mods
from momw_integrator.blacklist import prepare
from momw_integrator.display_tree import label_chain
from momw_integrator.text import norm_key
from momw_integrator.toml_edit import commit_toml

BASELINE_TIP = (
    "Capture the clean pack order with --no-customizations. openmw.cfg is "
    "left without customizations; Rebuild Config reapplies "
    "momw-customizations.toml"
)
REBUILD_TIP = (
    "Apply momw-customizations.toml on top of the baseline captured by "
    "Refresh Baseline"
)
CONFIGURE_TIP = "Review configurator flags, then Run"

# GTK renders a disabled control at roughly 55% strength, so a Locked row mixes
# 45% of the background into its text: same visual weight as the greyed checkbox.


def path_at_event(tree, event):
    # Button/motion events arrive on the bin window: x/y are already bin
    # coordinates; converting them would apply the scroll offset twice.
    return tree.get_path_at_pos(int(event.x), int(event.y))


def _menu_item(menu, text, cb, sensitive=True, tip=None):
    menu.append(menu_item(text, lambda *_: cb(), tip=tip, sensitive=sensitive))


def _popup_menu(menu, sel, event):
    """The shared context-menu tail: selection commands, then popup."""
    menu.append(Gtk.SeparatorMenuItem())
    _menu_item(menu, "Select all", lambda: sel.select_all())
    _menu_item(menu, "Clear selection", lambda: sel.unselect_all())
    menu.show_all()
    menu.popup_at_pointer(event)


class ModsScreen(ModsView, Gtk.Box):
    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app = app
        self.set_halign(Gtk.Align.FILL)
        self.set_valign(Gtk.Align.FILL)
        self.set_border_width(16)
        self.pages = {}
        self.rows = {key: [] for key, _t in TABS}
        self.nodes = {key: [] for key, _t in TABS}
        self.fresh_paths = set()
        self.fresh_plugins = set()
        self.collapsed_groups = set()
        self._fold_last = None
        self._fold_last_time = 0
        self.rule_report = []
        self.undo_stack = []
        self.configured = False
        self._nav_enabled = True
        self._pack_args = None
        self._rules_ok = False
        self._rules_missing = []
        self._rules_mlox = None
        # Step-3 read state (brief 35): loading until the cfg/TOML read resolves,
        # then ready (main/notice) or failed (reason + Retry). set_pack never
        # overrides loading/failed, so an unresolved read is never a verdict.
        self._mods_state = "loading"

        self.state = Gtk.Stack()
        self.state.set_transition_type(Gtk.StackTransitionType.NONE)

        loading = vbox(spacing=10)
        loading.set_halign(Gtk.Align.CENTER)
        loading.set_valign(Gtk.Align.CENTER)
        loading.set_hexpand(False)
        loading.set_size_request(MODS_LOADING_WIDTH, -1)
        self.loading_spinner = Gtk.Spinner()
        self.loading_spinner.set_size_request(32, 32)
        self.loading_spinner.set_halign(Gtk.Align.CENTER)
        loading.pack_start(self.loading_spinner, False, False, 0)
        note = dim("Reading openmw.cfg and momw-customizations.toml...", wrap=True)
        note.set_max_width_chars(52)
        note.set_halign(Gtk.Align.CENTER)
        note.set_xalign(0.5)
        loading.pack_start(note, False, False, 0)
        # Previous stays alive while the read is in flight (brief 35); the run
        # buttons live in main/notice and are not visible at all in loading.
        self.loading_prev = button(
            "Previous", lambda *_: app.goto("packs"), tip=step_tip(1)
        )
        self.loading_prev.set_halign(Gtk.Align.CENTER)
        loading.pack_start(self.loading_prev, False, False, 0)
        self.state.add_named(loading, "loading")

        notice = vbox(spacing=12)
        notice.set_halign(Gtk.Align.CENTER)
        notice.set_valign(Gtk.Align.CENTER)
        notice.set_hexpand(False)
        notice.set_size_request(MODS_STATE_WIDTH, -1)
        self.notice_head = Gtk.Label(xalign=0.0)
        self.notice_head.set_line_wrap(True)
        self.notice_head.set_max_width_chars(46)
        notice.pack_start(self.notice_head, False, False, 0)
        body = dim(
            "The mod files are on disk, but openmw.cfg has no data= entries for this "
            "pack yet. Run momw-configurator once to generate the load order, merged "
            "plugins and the navmesh cache. It opens in your own terminal and may ask "
            "for the paths of openmw-iniimporter and openmw-navmeshtool.",
            wrap=True,
        )
        body.set_max_width_chars(56)
        notice.pack_start(body, False, False, 0)
        self.notice_path = dim("", wrap=True)
        self.notice_path.set_max_width_chars(56)
        notice.pack_start(self.notice_path, False, False, 0)
        notice_nav = hbox()
        self.notice_prev = button(
            "Previous", lambda *_: app.goto("packs"), tip=step_tip(1)
        )
        notice_nav.pack_start(self.notice_prev, False, False, 0)
        notice_nav.pack_start(spacer(), True, True, 0)
        self.configure_btn = button(
            "Run momw-configurator",
            lambda *_: app.run_configurator(app.current_list()),
            style="suggested-action",
            tip=CONFIGURE_TIP,
        )
        notice_nav.pack_start(nav_pair(self.configure_btn), False, False, 0)
        notice.pack_start(notice_nav, False, False, 0)
        self.state.add_named(notice, "notice")

        failed = vbox(spacing=12)
        failed.set_halign(Gtk.Align.CENTER)
        failed.set_valign(Gtk.Align.CENTER)
        failed.set_hexpand(False)
        failed.set_size_request(MODS_STATE_WIDTH, -1)
        head = Gtk.Label(xalign=0.5)
        head.set_markup('<span size="x-large" weight="bold">Could not read configuration</span>')
        failed.pack_start(head, False, False, 0)
        self.failed_reason = dim("", wrap=True)
        self.failed_reason.set_max_width_chars(56)
        self.failed_reason.set_halign(Gtk.Align.CENTER)
        self.failed_reason.set_xalign(0.5)
        failed.pack_start(self.failed_reason, False, False, 0)
        failed_nav = hbox()
        self.failed_prev = button(
            "Previous", lambda *_: app.goto("packs"), tip=step_tip(1)
        )
        failed_nav.pack_start(self.failed_prev, False, False, 0)
        failed_nav.pack_start(spacer(), True, True, 0)
        self.retry_btn = button(
            "Retry", lambda *_: app.ensure_mods(), tip="Read openmw.cfg and the TOML again"
        )
        failed_nav.pack_start(nav_pair(self.retry_btn), False, False, 0)
        failed.pack_start(failed_nav, False, False, 0)
        self.state.add_named(failed, "failed")

        main = vbox(spacing=8)
        self.nb = Gtk.Notebook()
        self.nb.set_scrollable(True)
        for key, title in TABS:
            self.pages[key] = self._build(key)
            self.nb.append_page(self.pages[key]["root"], Gtk.Label(label=title))
        self.pending_page = self._build_pending()
        self.pending_index = self.nb.append_page(
            self.pending_page, Gtk.Label(label="Pending (0)")
        )
        self.nb.connect("switch-page", self._on_switch)
        main.pack_start(self.nb, True, True, 0)

        self.info = dim("")
        main.pack_start(self.info, False, False, 0)
        main.pack_start(Gtk.Separator(), False, False, 0)

        nav = hbox(spacing=6)
        self.baseline_btn = button(
            "Refresh Baseline",
            lambda *_: app.refresh_baseline(app.current_list()),
            tip=BASELINE_TIP,
        )
        self.rebuild_btn = button(
            "Rebuild Config",
            lambda *_: app.run_configurator(app.current_list()),
            tip=REBUILD_TIP,
        )
        nav.pack_start(self.rebuild_btn, False, False, 0)
        nav.pack_start(spacer(), True, True, 0)
        self.prev_btn = button(
            "Previous", lambda *_: app.goto("packs"), tip=step_tip(1)
        )
        self.sort_btn = button(
            "Sort", self.sort, style="suggested-action", tip="Dry-run sort preview"
        )
        nav.pack_start(nav_pair(self.prev_btn, self.sort_btn), False, False, 0)
        main.pack_start(nav, False, False, 0)
        self.state.add_named(main, "main")

        self.pack_start(frame("Mods", self.state), True, True, 0)
        # GTK contract: show the pages FIRST, then name the visible child.
        self.state.show_all()
        self.state.set_visible_child_name("loading")

    # ---------- state ----------
    def set_pack(self, name, configured, can_run, can_update):
        self._pack_args = (name, configured, can_run, can_update)
        self.configured = configured
        gate = self._nav_enabled
        # Engine veto (brief 24): NO configurator run may bypass the step-2 ban;
        # pending holds the buttons until the check settles. The up-to-date
        # precondition (owner follow-up to brief 34) holds them the same way:
        # the configurator reads the ACTIVE site's list definition, so the disk
        # must match the site first. Reason order: veto, then version.
        from momw_integrator import momw_api

        engine = self.app.openmw_gate()
        blocked = engine in ("block", "pending")
        verdict = momw_api.version_verdict(name)
        live = gate and bool(name and can_run) and not blocked and verdict == "clean"
        self.baseline_btn.set_sensitive(live)
        self.rebuild_btn.set_sensitive(live)
        self.configure_btn.set_sensitive(live)
        if blocked:
            reason = (
                openmw_block_tip(self.app) if engine == "block"
                else openmw_pending_tip(self.app)
            )
        elif verdict == "debt":
            reason = VERSION_DEBT_TIP
        elif verdict == "unknown":
            reason = unknown_reason(self.app, name)
        else:
            reason = ""
        self.baseline_btn.set_tooltip_text(reason or BASELINE_TIP)
        self.rebuild_btn.set_tooltip_text(reason or REBUILD_TIP)
        self.configure_btn.set_tooltip_text(reason or CONFIGURE_TIP)
        self.notice_head.set_markup(
            '<span size="x-large" weight="bold">Configurator has not been run for %s yet</span>'
            % GLib.markup_escape_text(name or "this pack")
        )
        self.notice_path.set_text(self.app.root_dir if name else "")
        self._apply_state_visibility()
        self._apply_sort_gate()

    def show_loading(self):
        self._mods_state = "loading"
        self._apply_state_visibility()

    def show_ready(self):
        """The read resolved: set_pack (from _build_model) draws main/notice in
        the same idle callback, so no intermediate frame shows a stale verdict."""
        self._mods_state = "ready"

    def show_failed(self, reason):
        self._mods_state = "failed"
        self.failed_reason.set_text(reason)
        self._apply_state_visibility()

    def _apply_state_visibility(self):
        if self._mods_state == "ready":
            self.loading_spinner.stop()
            self.state.set_visible_child_name("main" if self.configured else "notice")
        elif self._mods_state == "failed":
            self.loading_spinner.stop()
            self.state.set_visible_child_name("failed")
        else:
            self.loading_spinner.start()
            self.state.set_visible_child_name("loading")

    def set_nav_enabled(self, enabled):
        self._nav_enabled = enabled
        self.prev_btn.set_sensitive(enabled)
        self.notice_prev.set_sensitive(enabled)
        if self._pack_args:
            self.set_pack(*self._pack_args)
        self._apply_sort_gate()

    def set_rules_ready(self, ok, missing, mlox=None):
        self._rules_ok = bool(ok)
        self._rules_missing = list(missing)
        self._rules_mlox = mlox
        self._apply_sort_gate()

    def _mlox_instruction(self):
        mx = getattr(self, "_rules_mlox", None) or {}
        state = mx.get("state", "")
        if state == "missing":
            return ("MLOX not found: press Download MLOX on step 1, or install "
                    "mlox_linux into ~/.local/bin.")
        if state == "not_executable":
            return "MLOX is not executable - run chmod +x on it (step 1)."
        if state == "old":
            return ("MLOX %s is too old (need 1.1.5+): press Download MLOX on "
                    "step 1 to update." % mx.get("version", "?"))
        if state == "error":
            return "MLOX probe failed: %s" % mx.get("detail", "unknown reason")
        if state == "pending":
            return "Checking the MLOX version..."
        return ""

    def _apply_sort_gate(self):
        ok = self._nav_enabled and self.configured and self._rules_ok
        self.sort_btn.set_sensitive(ok)
        if ok:
            self.sort_btn.set_tooltip_text("Dry-run sort preview")
        elif not self._rules_ok:
            parts = [
                "Load the rules on step 1 first. Missing: "
                + ", ".join(self._rules_missing)
                + "."
            ]
            instruction = self._mlox_instruction()
            if instruction:
                parts.append(instruction)
            self.sort_btn.set_tooltip_text(" ".join(parts))
        else:
            self.sort_btn.set_tooltip_text("Select a configured mod pack first.")

    # ---------- pages ----------

    def _fold_click(self, tree, event, key):
        """Left-click on a group arrow (or double-click on its row) folds it."""
        found = path_at_event(tree, event)
        if not found:
            return False
        path, column, _cell_x, _cell_y = found
        page = self.pages[key]
        if column is not page["name_col"]:
            return False
        model = tree.get_model()
        it = model.get_iter(path)
        is_tree = page["is_tree"]
        # cell_x ignores level indentation, missing a child folder's drawn
        # slot; the slot bounds from get_cell_area are in bin coordinates.
        area = tree.get_cell_area(path, column)
        on_arrow = int(event.x) <= area.x + MARKER_WIDTH + 6
        double = event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
        if not (on_arrow or double):
            return False
        if not model.get_value(it, T_HEADER if is_tree else L_HEADER):
            # Folder arrows share the slot: click or double-click folds the tree.
            if is_tree and model.iter_has_child(it):
                if tree.row_expanded(path):
                    tree.collapse_row(path)
                else:
                    tree.expand_row(path, False)
                return True
            return False
        name = model.get_value(it, T_NAME if is_tree else L_NAME)
        group = GROUP_BY_TITLE.get(name)
        if group is None:
            return False
        mark = (key, group)
        # A double-click sends two presses; without the guard the second undo
        # the first, exactly as in RuleAdaptDialog.
        if mark == self._fold_last and event.time - self._fold_last_time < 320:
            return True
        self._fold_last, self._fold_last_time = mark, event.time
        if mark in self.collapsed_groups:
            self.collapsed_groups.discard(mark)
        else:
            self.collapsed_groups.add(mark)
        self._invalidate(key)
        return True

    def _click(self, tree, event, key):
        if event.button == 1:
            return self._fold_click(tree, event, key)
        if event.button != 3:
            return False
        found = path_at_event(tree, event)
        sel = tree.get_selection()
        row = None
        if found:
            if not sel.path_is_selected(found[0]):
                sel.unselect_all()
                sel.select_path(found[0])
            row = self._row(key, tree.get_model().get_iter(found[0]))
        rows = self._selected(key) or ([row] if row else [])
        menu = Gtk.Menu()
        item = partial(_menu_item, menu)

        if rows:
            suffix = " (%d)" % len(rows) if len(rows) > 1 else ""
            can_enable = any(not self._row_enabled(r) for r in rows)
            can_disable = any(
                self._row_enabled(r) and not self._row_locked(r) for r in rows
            )
            item(
                "Disable" + suffix,
                lambda: self.bulk(key, rows, False),
                can_disable,
                None if can_disable else "Already disabled, or locked by the game",
            )
            item(
                "Enable" + suffix,
                lambda: self.bulk(key, rows, True),
                can_enable,
                None if can_enable else "Already active",
            )
            if key == "base_paths":
                inherited = [
                    x
                    for x in rows
                    if getattr(x, "kind", None) == "inherited" and x.rule
                ]
                if inherited:
                    menu.append(Gtk.SeparatorMenuItem())
                    item(
                        "Remove parent rule '%s'" % inherited[0].rule,
                        lambda: self.remove_rule(inherited[0].rule),
                    )
            menu.append(Gtk.SeparatorMenuItem())
            is_plugins = key.endswith("plugins")
            short_label = "Copy plugin name" if is_plugins else "Copy relative path"
            short_tip = (
                "Copy the file name used in removeContent"
                if is_plugins
                else "Copy the path relative to its root, without the data leaf"
            )
            item(
                short_label,
                lambda: self.copy_path(rows[0]),
                bool(self._row_short_value(rows[0])),
                short_tip,
            )
            full = self._row_full_path(rows[0])
            item(
                "Copy full path",
                lambda: self.copy_full_path(rows[0]),
                bool(full),
                "Copy the absolute path on disk"
                if full
                else "No location on disk is known for this entry",
            )
            target = self._row_path(rows[0])
            exists = bool(target) and self.app.isdir(target)
            menu.append(Gtk.SeparatorMenuItem())
            item(
                "Open in File Manager",
                lambda: self.open_folder(rows[0]),
                exists,
                None if exists else "Folder does not exist on disk",
            )
            if key in ("base_paths", "custom_paths"):
                entry, reason = self._browser_entry(rows[0], key)
                url = entry.get("url") if entry else ""
                menu.append(Gtk.SeparatorMenuItem())
                item(
                    "Open in Browser",
                    lambda: self.open_in_browser(url),
                    bool(url),
                    None if url else (reason or "No browser url is known for this mod"),
                )
        else:
            item("Nothing under the cursor", lambda: None, False)
        if key == "custom_paths":
            model = tree.get_model()
            header = False
            if found:
                it = model.get_iter(found[0])
                header = bool(model.get_value(it, T_HEADER))
            sel_paths = sel.get_selected_rows()[1]
            check_paths = sel_paths or ([found[0]] if found else [])
            nested = any(
                not self._top_level_row(model, model.get_iter(p))
                for p in check_paths
            )
            targets, reason = self._umo_remove_targets(rows, header, nested)
            menu.append(Gtk.SeparatorMenuItem())
            suffix = " (%d)" % len(targets) if len(targets) > 1 else ""
            item(
                "Remove with umo" + suffix,
                lambda: self.app.remove_custom_mods(targets),
                bool(targets) and not reason,
                reason or "Remove the mod via umo; optionally move its folders to the trash",
            )
        _popup_menu(menu, sel, event)
        return True

    @staticmethod
    def _top_level_row(model, it):
        """Top of the mod tree: the parent is a group header or the root.

        Position, never has_children: a single-folder mod collapses to a
        childless top row and stays removable; a collapsed path deeper than
        custom/umo/<Mod> is still the top row of its mod.
        """
        parent = model.iter_parent(it)
        return parent is None or bool(model.get_value(parent, T_HEADER))

    def _umo_remove_targets(self, rows, header=False, nested=False):
        """Whole-mod targets under custom/umo, or the reason removal is blocked.

        Only the top-level row of a mod qualifies; any child row in the
        selection blocks the whole item, nothing is silently dropped.
        Resolution starts at settings mods_dir; no pack name is hardcoded.
        """
        if self.app.is_busy():
            return [], "A terminal job is already running"
        if not rows:
            return [], ("Group headers are not mods" if header
                        else "Select mod rows under custom/umo first")
        if nested:
            return [], "Select the top-level folder of the mod"
        mods_dir = self.app.mods_dir
        if not mods_dir:
            return [], "Set the mods folder on step 1 first"
        umo_root = os.path.join(mods_dir, "custom", "umo")
        targets = {}
        for node in rows:
            inside = []
            for p in getattr(node, "paths", None) or []:
                rel = os.path.relpath(p, umo_root)
                if rel.startswith(".."):
                    continue
                first = rel.split(os.sep)[0]
                if first and first != ".":
                    inside.append(first)
            if not inside:
                return [], "Only mods under custom/umo can be removed with umo"
            for name in inside:
                targets.setdefault(name, os.path.join(umo_root, name))
        for path in sorted(targets.values()):
            if not self.app.isdir(path):
                return [], "The mod folder is not on disk: " + path
        return sorted(targets.items()), ""

    # ---------- rendering lifecycle ----------

    # ---------- staged lookup ----------

    # ---------- shared state computation ----------

    # ---------- data ----------
    def _update_info(self):
        m = self.app.model
        if not m:
            return
        orph = sum(1 for r in self.rows["base_plugins"] if r["orphan"])
        off = sum(1 for r in self.rows["base_plugins"] if not r["enabled"])
        stale = sum(1 for r in self.rule_report if r.get("stale"))
        replaced = sum(1 for n in self.nodes["base_paths"] if n.replaced)
        staged = self.app.pending_edits().count()
        text = (
            "Base paths: %d - custom: %d - disabled plugins: %d - orphans: %d - "
            "stale removeData: %d - replaced: %d - pending: %d"
            % (
                len(m["base_paths"]),
                len(m["custom_paths"]),
                off,
                orph,
                stale,
                replaced,
                staged,
            )
        )
        if self.info.get_text() != text:
            self.info.set_text(text)

    def load(self, only=None):
        m = self.app.model
        if not m or not self.configured:
            return
        self._sync_fresh()
        targets = [only] if only else [k for k, _t in TABS]
        for key in targets:
            if key.endswith("plugins"):
                custom = key.startswith("custom")
                self.rows[key] = []
                names = m["custom_plugins"] if custom else m["base_plugins"]
                self._plugins(
                    key, names, custom, extra=() if custom else m["remove_content"]
                )
            else:
                custom = key.startswith("custom")
                self.nodes[key] = []
                paths = m["custom_paths"] if custom else m["base_paths"]
                self._path_nodes(key, paths, custom)
            self.pages[key]["dirty"] = True
            self.pages[key]["states_seen"] = None
        current = self.nb.get_current_page()
        visible = TABS[current][0] if 0 <= current < len(TABS) else None
        for key in targets:
            if key == visible:
                self.apply_filters(only=key)
        for index, (key, title) in enumerate(TABS):
            if key == "custom_paths":
                count = sum(
                    1 for n in self.nodes[key] if n.is_root and self._is_new(key, n)
                )
            elif key == "custom_plugins":
                count = sum(1 for r in self.rows[key] if self._is_new(key, r))
            else:
                continue
            label = "%s (%d new)" % (title, count) if count else title
            tab = self.nb.get_tab_label(self.pages[key]["root"])
            if isinstance(tab, Gtk.Label) and tab.get_text() != label:
                tab.set_size_request(MODS_TAB_WIDTH, -1)
                tab.set_xalign(0.5)
                tab.set_text(label)
        self._update_info()

    # ---------- interaction ----------
    def _toggled(self, _cell, path, key):
        page = self.pages[key]
        it = page["store"].get_iter(Gtk.TreePath(path))
        row = self._row(key, it)
        if row is None:
            return
        current = row.enabled if hasattr(row, "enabled") else row["enabled"]
        # Patching is cheap, so apply it in the same frame as the click.
        self.bulk(key, [row], not current)

    def _row(self, key, it):
        page = self.pages[key]
        if page["is_tree"]:
            return page["by_key"].get(page["store"].get_value(it, T_KEY))
        idx = page["store"].get_value(it, L_IDX)
        rows = self.rows.get(key, [])
        return rows[idx] if 0 <= idx < len(rows) else None

    def _selected(self, key):
        page = self.pages[key]
        model, paths = page["tree"].get_selection().get_selected_rows()
        out = []
        for p in paths:
            row = self._row(key, model.get_iter(p))
            if row:
                out.append(row)
        return out

    def _show_items(self, path):
        """Open the parent folder with this file selected, via FileManager1."""
        try:
            uri = Gio.File.new_for_path(path).get_uri()
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(
                bus,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1",
                None,
            )
            proxy.call_sync(
                "ShowItems",
                GLib.Variant("(ass)", ([uri], "")),
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
            return True
        except GLib.Error:
            return False

    def open_folder(self, row):
        folder = self._row_path(row)
        if not folder:
            self.app.say("No folder is known for this entry.")
            return
        if not os.path.isdir(folder):
            self.app.say("Folder does not exist on disk: " + folder)
            return
        if isinstance(row, dict):
            target = self._resolve_plugin_file(folder, row["name"])
            if target and self._show_items(target):
                self.app.say("Opened: " + target)
                return
        try:
            subprocess.Popen(
                ["xdg-open", folder],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.app.say("Opened: " + folder)
            return
        except (OSError, ValueError):
            pass
        uri = Gio.File.new_for_path(folder).get_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
            self.app.say("Opened: " + folder)
        except GLib.Error as exc:
            self.app.say("Could not open folder: %s" % exc.message)

    def _browser_entry(self, row, key):
        """(entry, reason) for the mod under this row, from the cache-query index.

        Identity/display come from umo_mods (keyed by name); matching to the row
        is by the mod folder (dir). base_paths matches the active pack's .mods,
        custom_paths matches custom.mods. A query failure or an unmatched folder
        yields no entry and a reason for the disabled item's tooltip.
        """
        if key == "custom_paths":
            pack = "custom"
            root = os.path.join(self.app.mods_dir or "", "custom", "umo")
        elif key == "base_paths":
            pack = self.app.current_list()
            root = (self.app.model or {}).get("root_dir") or os.path.join(
                self.app.mods_dir or "", pack
            )
        else:
            return None, "Only mod folders open in the browser"
        path = self._row_path(row)
        if not path:
            return None, "No folder is known for this entry"
        tools = getattr(self.app, "tools", None)
        try:
            index = umo_mods.query(tools.get("umo") if tools else "", pack)
        except RuntimeError as exc:
            return None, str(exc)
        if index.get("empty_cache"):
            return None, "cache empty, run umo sync"
        if not index["by_dir"]:
            return None, "No installed-mod cache for this list - sync it with umo"
        rel = os.path.relpath(path, root)
        if not rel.startswith(".."):
            for comp in rel.split(os.sep):
                entry = index["by_dir"].get(comp)
                if entry:
                    return entry, ""
        return None, "This folder is not a cached mod of the list"

    def open_in_browser(self, url):
        """Open the mod's page via gtk_show_uri, falling back to the host shim."""
        if not url:
            self.app.say("No browser url is known for this mod.")
            return
        try:
            Gtk.show_uri_on_window(self.app.win, url, Gdk.CURRENT_TIME)
            self.app.say("Opened: " + url)
            return
        except GLib.Error:
            pass
        try:
            subprocess.Popen(
                sandbox.host_command(["xdg-open", url]),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.app.say("Opened: " + url)
        except (OSError, ValueError):
            self.app.say("Could not open " + url)

    def _to_clipboard(self, value):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(value, -1)
        self.app.say("Copied: " + value)

    def copy_path(self, row):
        value = self._row_short_value(row)
        if not value:
            self.app.say("Nothing to copy for this entry.")
            return
        self._to_clipboard(value)

    def copy_full_path(self, row):
        value = self._row_full_path(row)
        if not value:
            self.app.say("No location on disk is known for this entry.")
            return
        self._to_clipboard(value)

    # ---------- data ----------

    # ---------- colour ----------

    # ---------- incremental patch ----------
    def patch_pending(self, kind, values):
        """Update rows in place; rebuild only when a new row must appear."""
        m = self.app.model
        tab = KIND_TAB.get(kind)
        if not m or tab is None or not self.configured:
            return
        page = self.pages.get(tab)
        if page is None:
            return
        if not page.get("rendered"):
            self.load(only=tab)
            return

        is_tree = page["is_tree"]
        store = page["store"]
        refs = page.get("row_refs") or {}
        staged = self._staged_keys(tab)
        keys = {norm_key(v) for v in values}
        before = (
            self._visible_keys(tab, page)
            if is_tree
            else self._visible_indices(tab, page)
        )
        changed = []
        touched = set()

        if is_tree:
            custom = tab.startswith("custom")
            prepared = [] if custom else prepare(m["remove_data"])
            for node in self.nodes.get(tab, []):
                if keys and not custom:
                    nk = node.key
                    if not any(
                        nk == k or nk.startswith(k + "/") or k.startswith(nk + "/")
                        for k in keys
                    ):
                        continue
                was = (node.state, node.enabled, node.mixed)
                self._node_state(node, m, prepared, custom, staged)
                if was != (node.state, node.enabled, node.mixed):
                    changed.append(node)
                    touched.add(node.key)
            if not custom:
                roots = {k.split("/")[0] for k in touched}
                self._mark_synthetic_roots(self.nodes[tab], only=roots)
                for node in self.nodes[tab]:
                    if node.is_root and node.key in roots and node not in changed:
                        changed.append(node)
        else:
            full_scope, index_ready, blocked_set, prepared = scope_inputs(self.app, m)
            for i, row in enumerate(self.rows.get(tab, [])):
                if keys and norm_key(row["name"]) not in keys:
                    continue
                was = (row["state"], row["enabled"], row["orphan"])
                self._row_state(
                    row, m, blocked_set, prepared, full_scope, index_ready, staged
                )
                if was != (row["state"], row["enabled"], row["orphan"]):
                    changed.append((i, row))

        after = (
            self._visible_keys(tab, page)
            if is_tree
            else self._visible_indices(tab, page)
        )
        if after - before:
            self.load(only=tab)
            return

        tree = page["tree"]
        gone = before - after
        if gone:
            tree.freeze_child_notify()
            try:
                ordered = (
                    sorted(gone, key=lambda k: k.count("/"), reverse=True)
                    if is_tree
                    else sorted(gone, reverse=True)
                )
                for ident in ordered:
                    ref = refs.get(ident)
                    if ref is None or not ref.valid():
                        continue
                    store.remove(store.get_iter(ref.get_path()))
            finally:
                tree.thaw_child_notify()

        tree.freeze_child_notify()
        try:
            if is_tree:
                for node in changed:
                    if node.key not in after:
                        continue
                    ref = refs.get(node.key)
                    if ref is None or not ref.valid():
                        continue
                    fg, bg = self._node_colors(node)
                    store.set(
                        store.get_iter(ref.get_path()),
                        [T_ON, T_INCONS, T_STATE, T_FG, T_BG],
                        [node.enabled, node.mixed, node.state, fg, bg],
                    )
            else:
                for i, row in changed:
                    if i not in after:
                        continue
                    ref = refs.get(i)
                    if ref is None or not ref.valid():
                        continue
                    fg, bg = self._plugin_colors(row)
                    store.set(
                        store.get_iter(ref.get_path()),
                        [L_ON, L_INCONS, L_STATE, L_FG, L_BG, L_ACT],
                        [row["enabled"], False, row["state"], fg, bg, row["act"]],
                    )
        finally:
            tree.thaw_child_notify()

        self._rebuild_state_filter(tab, page)
        self._sync_headers(tab)
        total = len(self.nodes.get(tab, [])) if is_tree else len(self.rows.get(tab, []))
        page["count"].set_text("%d / %d" % (len(after), total))
        self._update_info()

    # ---------- staged edits ----------
    def undo(self, *_):
        if not self.undo_stack:
            self.app.say("Nothing to undo.")
            return
        label, restore = self.undo_stack.pop()
        restore()
        self.app.reload_mods(quiet=True)
        self.app.say("Undone: " + label)

    def bulk(self, key, rows, enable):
        m = self.app.model
        if not m or not rows:
            return
        if not enable:
            rows = [r for r in rows if not self._row_locked(r)]
            if not rows:
                self.app.say("Locked entries cannot be disabled.")
                return
        if key == "base_plugins":
            self.app.set_pending("remove_content", [r["name"] for r in rows], enable)
        elif key == "base_paths":
            # removeData values are relative to root_dir, the same form as node.raw
            # and as the rules already on disk. node.paths are absolute, so they are
            # converted: an absolute rule cannot be matched back to its tree row,
            # which leaves the checkbox untouched and shows a mangled target.
            root = self.app.root_dir
            values = []
            for node in rows:
                paths = getattr(node, "paths", None)
                if paths:
                    for p in paths:
                        try:
                            values.append(os.path.relpath(p, root))
                        except ValueError:
                            values.append(p)
                else:
                    values.append(node.raw)
            self.app.set_pending("remove_data", list(dict.fromkeys(values)), enable)
        elif key == "custom_plugins":
            self.app.set_pending("custom_plugins", [r["name"] for r in rows], enable)
        else:
            values = [p for node in rows for p in node.paths]
            self.app.set_pending("custom_paths", values, enable)

    def remove_rule(self, rule):
        if not self.app.model:
            return
        self.app.set_pending("remove_data", [rule], True)

    def focus_search(self):
        index = self.nb.get_current_page()
        if 0 <= index < len(TABS):
            self.pages[TABS[index][0]]["search"].grab_focus()

    # ---------- pending tab ----------
    def _build_pending(self):
        root = vbox(spacing=8)
        root.set_border_width(8)
        root.pack_start(
            dim(
                "Checkbox edits are staged here instead of rewriting files on every "
                "click. Accept writes them once, Reject drops them. Double-click a "
                "row to forget it; the context menu offers the same. "
                "Staged edits survive an app restart.",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        self.pending_store = Gtk.ListStore(str, str, str, str, str, str, str)
        tree = Gtk.TreeView(model=self.pending_store)
        tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        tree.set_fixed_height_mode(True)

        target = Gtk.CellRendererText()
        target.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
        tc = Gtk.TreeViewColumn("Target", target, text=0)  # pyright: ignore[reportCallIssue]
        tc.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        tc.set_fixed_width(360)
        tc.set_expand(True)
        tc.set_resizable(True)
        tree.append_column(tc)
        kc = Gtk.TreeViewColumn("Kind", Gtk.CellRendererText(), text=1)  # pyright: ignore[reportCallIssue]
        kc.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        kc.set_fixed_width(84)
        kc.set_resizable(True)
        tree.append_column(kc)
        bc = Gtk.TreeViewColumn("Before", Gtk.CellRendererText(), text=2)  # pyright: ignore[reportCallIssue]
        bc.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        bc.set_fixed_width(112)
        tree.append_column(bc)
        ac = Gtk.TreeViewColumn("After", Gtk.CellRendererText(), text=3)  # pyright: ignore[reportCallIssue]
        ac.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        ac.set_fixed_width(112)
        tree.append_column(ac)

        tree.set_has_tooltip(True)
        tree.connect("query-tooltip", self._pending_tip)
        tree.connect("button-press-event", self._pending_click)
        tree.connect("row-activated", self._pending_activated)
        self.pending_tree = tree
        root.pack_start(scrolled(tree), True, True, 0)
        self.pending_info = dim("")
        root.pack_start(self.pending_info, False, False, 0)
        bar = hbox(spacing=6)
        self.accept_btn = button(
            "Accept changes",
            lambda *_: self.app.commit_pending(),
            style="suggested-action",
            tip="Write all staged edits to their files at once",
        )
        bar.pack_start(self.accept_btn, False, False, 0)
        self.reject_btn = button(
            "Reject changes",
            lambda *_: self.app.reject_pending(),
            style="destructive-action",
            tip="Drop all staged edits, keep the files as they are",
        )
        bar.pack_start(self.reject_btn, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        root.pack_start(bar, False, False, 0)
        return root

    def _pending_activated(self, tree, path, _column):
        """Double-click forgets the staged change at once (owner 12-12: the
        countdown / progress-fill draft was cancelled)."""
        row = self.pending_store[path]
        self.app.drop_pending_entries([(row[5], row[6], row[4])])

    def _pending_click(self, tree, event):
        if event.button != 3:
            return False
        store = self.pending_store
        sel = tree.get_selection()
        found = path_at_event(tree, event)
        if found and not sel.path_is_selected(found[0]):
            sel.unselect_all()
            sel.select_path(found[0])
        rows = [store[p] for p in sel.get_selected_rows()[1]]
        if not rows and found:
            rows = [store[found[0]]]
        items = [(r[5], r[6], r[4]) for r in rows]
        short_value = rows[0][0] if rows else ""
        full_value = rows[0][4] if rows else ""

        menu = Gtk.Menu()
        item = partial(_menu_item, menu)

        if items:
            suffix = " (%d)" % len(items) if len(items) > 1 else ""
            item(
                "Remove from Pending" + suffix,
                lambda: self.app.drop_pending_entries(items),
                True,
                "Forget the staged change; files on disk stay untouched",
            )
            menu.append(Gtk.SeparatorMenuItem())
            item(
                "Copy path", lambda: self._to_clipboard(short_value), bool(short_value)
            )
            item(
                "Copy full path",
                lambda: self._to_clipboard(full_value),
                bool(full_value),
            )
        else:
            item("Nothing under the cursor", lambda: None, False)
        _popup_menu(menu, sel, event)
        return True

    def _pending_tip(self, tree, x, y, _kb, tip):
        bx, by = tree.convert_widget_to_bin_window_coords(x, y)
        found = tree.get_path_at_pos(bx, by)
        if not found:
            return False
        row = tree.get_model()[found[0]]
        text = "%s\n%s: %s -> %s" % (row[4], row[1], row[2], row[3])
        text += "\nDouble-click to forget"
        tip.set_markup(GLib.markup_escape_text(text))
        tree.set_tooltip_row(tip, found[0])
        return True

    def refresh_pending(self):
        pending = self.app.pending_edits()
        # Preorder walk: children overwrite parents, so each data path maps to
        # its deepest visible row and Target mirrors the paths tree.
        by_path = {}
        for key in ("base_paths", "custom_paths"):
            for node in self.nodes.get(key, []):
                for p in node.paths:
                    by_path[p] = node
        root = self.app.root_dir

        def resolve(kind, value):
            key = os.path.join(root, value) if kind == "remove_data" else value
            node = by_path.get(key)
            return label_chain(node) if node is not None else None

        rows = pending.rows(self._base_categories(), resolve=resolve)
        self.pending_store.clear()
        for target, label, before, after, value, kind, action in rows:
            self.pending_store.append(
                [target, label, before, after, value, kind, action]
            )
        n = len(rows)
        info = "%d staged change(s)" % n
        if self.pending_info.get_text() != info:
            self.pending_info.set_text(info)
        self.accept_btn.set_sensitive(bool(n))
        self.reject_btn.set_sensitive(bool(n))
        label = "Pending (%d)" % n
        if getattr(self, "_pending_label", None) != label:
            self._pending_label = label
            tab = self.nb.get_tab_label(self.pending_page)
            if isinstance(tab, Gtk.Label):
                tab.set_size_request(PENDING_TAB_WIDTH, -1)
                tab.set_xalign(0.5)
                tab.set_text(label)
            else:
                self.nb.set_tab_label_text(self.pending_page, label)

    # ---------- sort ----------
    def sort(self, *_):
        if not self._rules_ok:
            self.app.say(
                "Load MLOX rules, MOMW seeds and the MLOX CLI on step 1 first."
            )
            return
        if not self.app._require_sync("Sort"):
            return
        self.app.run_sort_async(self._show_merge)

    def _show_merge(self, result):
        dlg = MergeDialog(self.app, result)
        answer = dlg.run()
        dlg.destroy()
        if answer == Gtk.ResponseType.OK:
            if not self.app._require_sync("Apply"):
                return
            # Owner decision (brief 10): prompt even when the sort is idempotent -
            # openmw.cfg may still be stale, so an unchanged TOML is not a reason
            # to skip the Rebuild offer.
            commit_toml(self.app.settings["customizations"], result.toml)
            self.app.reload_mods(quiet=True)
            self.app.say("Applied. Press Rebuild Config to regenerate openmw.cfg.")
            self.app.run_after_migration(self._prompt_rebuild)
        else:
            self.app.say("Dry-run finished - file unchanged.")

    def _prompt_rebuild(self):
        """Offer Rebuild Config after a real Apply; consent reuses the button path."""
        pack = self.app.current_list()
        if not pack or getattr(self, "_rebuild_prompt_open", False):
            return
        self._rebuild_prompt_open = True
        try:
            dlg = RebuildPromptDialog(self.app, pack)
            answer = dlg.run()
            dlg.destroy()
        finally:
            self._rebuild_prompt_open = False
        if answer == Gtk.ResponseType.OK:
            self.app.run_configurator(pack)
            return
        from momw_integrator import freshness

        freshness.tracker().owe(pack)
        screen = self.app.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        self.app.say("Rebuild postponed - use Rebuild Config on step 3 to apply it.")
