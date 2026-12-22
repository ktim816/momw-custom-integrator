"""ModsScreen pending mixin: staged edits, bulk/undo and the Pending tab."""
from functools import partial
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gtk, Pango

from gui.app_status import BUSY_MSG
from gui.screens.mods_state import KIND_TAB
from gui.screens.mods_state import L_ACT
from gui.screens.mods_state import L_BG
from gui.screens.mods_state import L_FG
from gui.screens.mods_state import L_INCONS
from gui.screens.mods_state import L_ON
from gui.screens.mods_state import L_STATE
from gui.screens.mods_state import T_BG
from gui.screens.mods_state import T_FG
from gui.screens.mods_state import T_INCONS
from gui.screens.mods_state import T_ON
from gui.screens.mods_state import T_STATE
from gui.screens.mods_state import scope_inputs
from gui.widgets import PENDING_TAB_WIDTH
from gui.widgets import button
from gui.widgets import dim
from gui.widgets import hbox
from gui.widgets import scrolled
from gui.widgets import spacer
from gui.widgets import vbox

from momw_integrator.blacklist import prepare
from momw_integrator.display_tree import label_chain
from momw_integrator.text import norm_key, plural
from momw_integrator.theme import C

from gui.screens.mods_menu import _menu_item, _popup_menu, path_at_event

# State-column tint, from the theme palette: Disabled red, Enabled green,
# Generated the same warn tint the Base Plugins table uses for Generated.
_STATE_COLORS = {
    "Disabled": ("bad", "row_bad"),
    "Enabled": ("ok", "row_ok"),
    "Generated": ("warn", "row_warn"),
}


class ModsPending:
    def patch_pending(self, kind, values):
        """Update rows in place; rebuild only when a new row must appear."""
        m = self.app.model
        tab = KIND_TAB.get(kind)
        if not m or tab is None:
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

    def undo(self, *_):
        if self.app.is_busy():
            self.app.say(BUSY_MSG)
            return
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
        before_cell = Gtk.CellRendererText()
        bc = Gtk.TreeViewColumn("Before", before_cell, text=2)  # pyright: ignore[reportCallIssue]
        bc.set_cell_data_func(before_cell, self._pending_state_cell, 2)
        bc.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        bc.set_fixed_width(112)
        tree.append_column(bc)
        after_cell = Gtk.CellRendererText()
        ac = Gtk.TreeViewColumn("After", after_cell, text=3)  # pyright: ignore[reportCallIssue]
        ac.set_cell_data_func(after_cell, self._pending_state_cell, 3)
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

    def _pending_state_cell(self, _column, cell, model, it, col):
        """Tint a Before/After cell by its state, using theme tokens."""
        keys = _STATE_COLORS.get(model.get_value(it, col))
        cell.set_property("foreground-set", bool(keys))
        cell.set_property("background-set", bool(keys))
        if keys:
            cell.set_property("foreground", C[keys[0]])
            cell.set_property("background", C[keys[1]])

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
        info = plural(n, "staged change")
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
