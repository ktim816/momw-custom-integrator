"""ModsScreen view mixin: page builders, filters, renderers."""


import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from typing import TYPE_CHECKING, Any

from gi.repository import GLib, Gtk, Pango

from gui.screens.mods_state import HINTS, L_ACT, L_BG, L_DATE, L_FG, L_HEADER, L_INCONS, L_NAME, L_ON, L_SHOW_ON, L_STATE, L_XALIGN, LOCKED_DIM, T_ACT, T_BG, T_DATE, T_FG, T_HEADER, T_INCONS, T_NAME, T_ON, T_SHOW_ON, T_STATE, T_XALIGN, TABS, ModsState
from gui import strike
from gui.strike import MARKER_WIDTH, StateToggle, StrikeCellRenderer
from gui.widgets import bold, dim, hbox, scrolled, smart_match, vbox

if TYPE_CHECKING:
    pass


# Padding of the step-3 On column, in px. The width gate imports this
# constant, so tuning the value never breaks the gate.
from gui.screens.mods_view_render import ModsViewRender
from gui.screens.mods_view_state import ModsViewState
from gui.screens.mods_rows import ModsRows
from gui.screens.mods_view_util import ON_PAD as ON_PAD, _dim_hex, _rgba_hex as _rgba_hex


class ModsView(ModsViewRender, ModsViewState, ModsRows, ModsState):
    nb: Gtk.Notebook

    if TYPE_CHECKING:

        def _click(self, *args: Any, **kwargs: Any) -> Any: ...
        def _toggled(self, *args: Any, **kwargs: Any) -> Any: ...

    def _build(self, key):
        root = vbox(spacing=6)
        root.set_border_width(8)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search: tokens, !exclusions, mod names, path fragments")
        search.set_hexpand(True)
        search.connect("search-changed", lambda *_: self._invalidate(key))
        root.pack_start(search, False, False, 0)

        hint_row = hbox(spacing=8)
        hint_row.pack_start(dim(HINTS[key], wrap=True), True, True, 0)
        count = dim("")
        hint_row.pack_start(count, False, False, 0)
        root.pack_start(hint_row, False, False, 0)

        is_tree = key.endswith("paths")
        if is_tree:
            store = Gtk.TreeStore(
                str,
                int,
                bool,
                bool,
                str,
                str,
                str,
                str,
                str,
                str,
                bool,
                bool,
                bool,
                float,
                bool,
                str,
            )
        else:
            store = Gtk.ListStore(
                bool, str, str, str, str, int, bool, bool, bool, float, bool, str
            )
        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(True)
        tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        tree.set_fixed_height_mode(True)
        if is_tree:
            # Folder arrows live in the renderer slot; native expanders
            # would leave an unpainted strip left of the group band.
            tree.set_show_expanders(False)
            tree.set_enable_tree_lines(True)

        page = {
            "root": root,
            "store": store,
            "tree": tree,
            "search": search,
            "count": count,
            "is_tree": is_tree,
            "rendered": False,
            "dirty": True,
            "sort": {"key": None, "desc": False},
            "by_key": {},
            "row_refs": {},
            "state_radios": {},
            "states_seen": None,
            "building": False,
            "has_expandable": False,
        }

        tog = StateToggle()
        tog.set_property("xalign", 0.5)
        tog.connect("toggled", self._toggled, key)
        # Exactly one cell is visible per row, so the visible one expands
        # to the whole column and xalign centers it across the column.
        fill = StrikeCellRenderer()
        on_col = Gtk.TreeViewColumn("On")
        on_col.pack_start(tog, True)
        on_col.pack_start(fill, True)
        if is_tree:
            on_col.add_attribute(tog, "active", T_ON)
            on_col.add_attribute(tog, "inconsistent", T_INCONS)
            on_col.add_attribute(tog, "activatable", T_ACT)
            on_col.add_attribute(tog, "visible", T_SHOW_ON)
            on_col.add_attribute(tog, "cell-background", T_BG)
            on_col.add_attribute(fill, "background", T_BG)
        else:
            on_col.add_attribute(tog, "active", L_ON)
            on_col.add_attribute(tog, "inconsistent", L_INCONS)
            on_col.add_attribute(tog, "activatable", L_ACT)
            on_col.add_attribute(tog, "visible", L_SHOW_ON)
            on_col.add_attribute(tog, "cell-background", L_BG)
            on_col.add_attribute(fill, "background", L_BG)
        on_col.set_cell_data_func(fill, self._band_visible, is_tree)
        on_col.set_cell_data_func(tog, self._on_state, is_tree)
        on_col.set_fixed_width(self._on_width(tree, tog))
        on_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        on_col.set_alignment(0.5)
        tree.append_column(on_col)

        nr = StrikeCellRenderer()
        nr.ellipsize = Pango.EllipsizeMode.MIDDLE
        base_title = "Mod name" if is_tree else "Plugin name"
        # One renderer owns the arrow slot and the band, so no unpainted
        # strip is left between cells; bold/italic stay per-row attributes.
        name_col = Gtk.TreeViewColumn(base_title)
        name_col.pack_start(nr, True)
        if is_tree:
            name_col.add_attribute(nr, "foreground", T_FG)
            name_col.add_attribute(nr, "background", T_BG)
        else:
            name_col.add_attribute(nr, "foreground", L_FG)
            name_col.add_attribute(nr, "background", L_BG)
        name_col.set_cell_data_func(nr, self._name_state, (is_tree, tree, key))
        name_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        name_col.set_fixed_width(360)
        name_col.set_expand(True)
        name_col.set_resizable(True)
        name_col.set_clickable(True)
        name_col.connect("clicked", lambda *_: self._cycle_name_sort(key))
        tree.append_column(name_col)
        if is_tree:
            tree.set_expander_column(name_col)
        page["name_col"] = name_col
        page["name_title"] = base_title

        sr = StrikeCellRenderer()
        sr.ellipsize = Pango.EllipsizeMode.END
        state_col = Gtk.TreeViewColumn("State")
        state_col.pack_start(sr, True)
        if is_tree:
            state_col.add_attribute(sr, "foreground", T_FG)
            state_col.add_attribute(sr, "background", T_BG)
            state_col.add_attribute(sr, "xalign", T_XALIGN)
        else:
            state_col.add_attribute(sr, "foreground", L_FG)
            state_col.add_attribute(sr, "background", L_BG)
            state_col.add_attribute(sr, "xalign", L_XALIGN)
        state_col.set_cell_data_func(sr, self._state_state, (is_tree, tree))
        state_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        state_col.set_fixed_width(172)
        state_col.set_resizable(True)
        state_col.set_clickable(True)
        state_col.connect("clicked", lambda *_: self._open_state_pop(key))
        tree.append_column(state_col)
        page["state_col"] = state_col

        dr = StrikeCellRenderer()
        dr.ellipsize = Pango.EllipsizeMode.END
        date_col = Gtk.TreeViewColumn("Last updated")
        date_col.pack_start(dr, True)
        if is_tree:
            date_col.add_attribute(dr, "foreground", T_FG)
            date_col.add_attribute(dr, "background", T_BG)
        else:
            date_col.add_attribute(dr, "foreground", L_FG)
            date_col.add_attribute(dr, "background", L_BG)
        date_col.set_cell_data_func(dr, self._date_state, (is_tree, tree))
        date_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        date_col.set_fixed_width(150)
        date_col.set_resizable(True)
        date_col.set_clickable(True)
        date_col.connect("clicked", lambda *_: self._cycle_date_sort(key))
        tree.append_column(date_col)
        page["date_col"] = date_col

        state_box = vbox(spacing=4)
        state_box.set_border_width(12)
        state_box.pack_start(bold("Show state"), False, False, 0)
        filter_box = vbox(spacing=2)
        state_box.pack_start(filter_box, False, False, 0)
        state_box.show_all()
        page["state_box"] = state_box
        page["filter_box"] = filter_box

        tree.connect("button-press-event", self._click, key)
        # Every tab tooltips a mod row outside the umo cache ("not in umo
        # cache", brief 61). Custom rows otherwise carry no hover tooltip.
        tree.set_has_tooltip(True)
        tree.connect("query-tooltip", self._base_tip, key)
        root.pack_start(scrolled(tree), True, True, 0)
        root.set_focus_child(tree)
        return page

    def _locked_tint(self, _column, cell, model, it, data):
        """Dim Locked rows the way GTK dims a disabled checkbox.

        Runs as a cell data func after attribute binding on every draw, so the
        tint survives later model writes such as the pending-changes repaint.
        Header rows are skipped: their toggle is hidden, not disabled.
        """
        is_tree, tree = data
        if is_tree:
            if model.get_value(it, T_HEADER) or model.get_value(it, T_ACT):
                return
            fg = model.get_value(it, T_FG)
            bg = model.get_value(it, T_BG)
        else:
            if model.get_value(it, L_HEADER) or model.get_value(it, L_ACT):
                return
            fg = model.get_value(it, L_FG)
            bg = model.get_value(it, L_BG)
        cell.set_property("foreground", _dim_hex(tree, fg, bg, LOCKED_DIM))

    def _row_marker(self, model, it, tree, is_tree):
        if is_tree and model.iter_has_child(it):
            path = model.get_path(it)
            return strike.ARROW_OPEN if tree.row_expanded(path) else strike.ARROW_SHUT
        return None

    @staticmethod
    def _band_visible(_col, cell, model, it, is_tree):
        """The band cell exists only on rows where the toggle is hidden."""
        show = model.get_value(it, T_SHOW_ON if is_tree else L_SHOW_ON)
        cell.set_property("visible", not show)


    def _name_state(self, column, cell, model, it, data):
        is_tree, tree, key = data
        header = model.get_value(it, T_HEADER if is_tree else L_HEADER)
        cell.lines = [model.get_value(it, T_NAME if is_tree else L_NAME)]
        cell.bold = bool(header)
        cell.italic = False
        cell.marker = self._row_marker(model, it, tree, is_tree)
        # The arrow slot is reserved only while the list has expandable rows;
        # a flat plugin list aligns its text with the column header instead.
        cell.marker_slot = MARKER_WIDTH if self.pages[key]["has_expandable"] else 0
        self._locked_tint(column, cell, model, it, (is_tree, tree))

    def _state_state(self, column, cell, model, it, data):
        is_tree, _tree = data
        header = model.get_value(it, T_HEADER if is_tree else L_HEADER)
        cell.lines = [model.get_value(it, T_STATE if is_tree else L_STATE)]
        cell.bold = False
        cell.italic = bool(header)
        self._locked_tint(column, cell, model, it, data)

    def _date_state(self, column, cell, model, it, data):
        is_tree, _tree = data
        cell.lines = [model.get_value(it, T_DATE if is_tree else L_DATE)]
        cell.bold = False
        cell.italic = False
        self._locked_tint(column, cell, model, it, data)


    def _visible_keys(self, key, page):
        """Tree rows that pass the filter, plus their ancestors and descendants."""
        nodes = self.nodes.get(key, [])
        query = page["search"].get_text()
        hits = {
            n.key
            for n in nodes
            if self._state_allowed(page, n.state)
            and smart_match(query, n.label, n.raw, n.state, n.rule or "")
        }
        keep = set(hits)
        for node in nodes:
            if node.key not in hits:
                continue
            parts = node.key.split("/")
            for i in range(1, len(parts)):
                keep.add("/".join(parts[:i]))
            for desc in node.walk():
                keep.add(desc.key)
        return keep

    def _visible_indices(self, key, page):
        """List rows that pass the search and the state filter."""
        query = page["search"].get_text()
        out = set()
        for i, r in enumerate(self.rows.get(key, [])):
            if not self._state_allowed(page, r["state"]):
                continue
            if smart_match(query, r["name"], r["state"], r["where"]):
                out.add(i)
        return out

    def _base_tip(self, tree, x, y, _kb, tip, key):
        """A mod row outside the umo cache names that fact. Child folders carry
        no tooltip (owner 12-13)."""
        bx, by = tree.convert_widget_to_bin_window_coords(x, y)
        found = tree.get_path_at_pos(bx, by)
        if not found:
            return False
        row = self._row(key, tree.get_model().get_iter(found[0]))
        if row is None:
            return False
        if not isinstance(row, dict):
            if getattr(row, "not_in_cache", False):
                tip.set_text("not in umo cache")
                tree.set_tooltip_row(tip, found[0])
                return True
        return False

    def _cycle_name_sort(self, key):
        sort = self.pages[key]["sort"]
        if sort["key"] != "name":
            sort["key"], sort["desc"] = "name", False
        elif not sort["desc"]:
            sort["desc"] = True
        else:
            sort["key"], sort["desc"] = None, False
        self._invalidate(key)

    def _cycle_date_sort(self, key):
        sort = self.pages[key]["sort"]
        if sort["key"] != "date":
            sort["key"], sort["desc"] = "date", False
        elif not sort["desc"]:
            sort["desc"] = True
        else:
            sort["key"], sort["desc"] = None, False
        self._invalidate(key)

    def _sync_headers(self, key):
        page = self.pages[key]
        sort = page["sort"]
        active = sort["key"] == "name"
        page["name_col"].set_sort_indicator(active)
        if active:
            page["name_col"].set_sort_order(
                Gtk.SortType.DESCENDING if sort["desc"] else Gtk.SortType.ASCENDING
            )
        active = sort["key"] == "date"
        page["date_col"].set_sort_indicator(active)
        if active:
            page["date_col"].set_sort_order(
                Gtk.SortType.DESCENDING if sort["desc"] else Gtk.SortType.ASCENDING
            )
        filtered = self._selected_state(page) is not None
        page["state_col"].set_title("State *" if filtered else "State")

    def _invalidate(self, key):
        page = self.pages.get(key)
        if page is None:
            return
        page["dirty"] = True
        current = self.nb.get_current_page()
        if 0 <= current < len(TABS) and TABS[current][0] == key:
            self.apply_filters(only=key)

    def _on_switch(self, _nb, _child, index):
        if index >= len(TABS):
            return
        key = TABS[index][0]
        page = self.pages.get(key)
        if page is None:
            return
        if page["dirty"]:
            self.apply_filters(only=key)
        self._focus_tree(page["tree"])

    def _focus_tree(self, tree):
        if tree.get_realized():
            tree.grab_focus()
        return False


    def apply_filters(self, only=None):
        if not self.pages:
            return
        for key in [only] if only else list(self.pages):
            page = self.pages.get(key)
            if page is None:
                continue
            self._rebuild_state_filter(key, page)
            self._sync_headers(key)
            if page["is_tree"]:
                shown = self._render_tree(key, page)
                total = len(self.nodes.get(key, []))
            else:
                shown = self._render_list(key, page)
                total = len(self.rows.get(key, []))
            page["count"].set_text("%d / %d" % (shown, total))
            page["dirty"] = False

    def _restore_view(self, tree, scroll):
        """Re-apply the scroll position without letting a frame draw at zero."""
        adj = tree.get_vadjustment()

        def clamp(*_args):
            top = max(0.0, adj.get_upper() - adj.get_page_size())
            want = min(scroll, top)
            if abs(adj.get_value() - want) > 0.5:
                adj.set_value(want)

        handler = adj.connect("changed", clamp)
        clamp()

        def finish():
            clamp()
            try:
                adj.disconnect(handler)
            except (TypeError, ValueError):
                pass
            return False

        GLib.idle_add(finish)
        return False
