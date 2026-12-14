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


import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk

from gui.screens.mods_state import GROUP_BY_TITLE, L_HEADER, L_IDX, L_NAME, T_HEADER, T_KEY, T_NAME, TABS
from gui.screens.mods_view import ModsView
from gui.screens.packs import (
    VERSION_DEBT_TIP,
    openmw_block_tip,
    openmw_pending_tip,
    unknown_reason,
)
from gui.screens.rule_migration import MARKER_WIDTH
from gui.widgets import MODS_LOADING_WIDTH, MODS_STATE_WIDTH, MODS_TAB_WIDTH, button, dim, frame, hbox, nav_pair, spacer, step_tip, vbox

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
from gui.screens.mods_actions import ModsActions
from gui.screens.mods_menu import path_at_event
from gui.screens.mods_pending import ModsPending


class ModsScreen(ModsPending, ModsActions, ModsView, Gtk.Box):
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
            "plugins and the navmesh cache. It runs in the embedded terminal and may "
            "ask for the paths of openmw-iniimporter and openmw-navmeshtool.",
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


    # ---------- rendering lifecycle ----------

    # ---------- staged lookup ----------

    # ---------- shared state computation ----------

    # ---------- data ----------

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


    # ---------- data ----------

    # ---------- colour ----------

    # ---------- incremental patch ----------

    # ---------- staged edits ----------


    def focus_search(self):
        index = self.nb.get_current_page()
        if 0 <= index < len(TABS):
            self.pages[TABS[index][0]]["search"].grab_focus()

    # ---------- pending tab ----------


    # ---------- sort ----------


