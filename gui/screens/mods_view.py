"""ModsScreen view mixin: page builders, filters, renderers."""

import time

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from typing import TYPE_CHECKING, Any

from gi.repository import Gdk, GLib, Gtk, Pango

from gui.screens.mods_state import (
    GROUP_BY_TITLE,
    GROUP_NEW,
    GROUP_TITLE,
    HINTS,
    L_ACT,
    L_BG,
    L_FG,
    L_HEADER,
    L_IDX,
    L_INCONS,
    L_NAME,
    L_ON,
    L_SHOW_ON,
    L_STATE,
    L_XALIGN,
    LOCKED_DIM,
    T_ACT,
    T_BG,
    T_FG,
    T_HEADER,
    T_INCONS,
    T_KEY,
    T_NAME,
    T_ON,
    T_SHOW_ON,
    T_STATE,
    T_XALIGN,
    TABS,
    ModsState,
)
from gui.screens.rule_migration import ARROW_OPEN, ARROW_SHUT, MARKER_WIDTH
from gui.strike import StrikeCellRenderer
from gui.widgets import (
    bold,
    dim,
    hbox,
    scrolled,
    smart_match,
    vbox,
)
from momw_integrator.theme import C

if TYPE_CHECKING:
    pass


def _dim_hex(tree, fg, bg, amount):
    """Blend a row's effective text colour toward its effective background.

    Ordinary rows carry empty colour strings and inherit from the theme, so an
    empty value must be resolved from the widget's style context rather than
    treated as "nothing to dim" - that early return is why Locked rows stayed at
    full contrast.
    """
    ctx = tree.get_style_context()
    a = Gdk.RGBA()
    if not (fg and a.parse(fg)):
        a = ctx.get_color(Gtk.StateFlags.NORMAL)
    b = Gdk.RGBA()
    if not (bg and b.parse(bg)):
        found, base = ctx.lookup_color("theme_base_color")
        if not found:
            found, base = ctx.lookup_color("theme_bg_color")
        b = base if found else ctx.get_background_color(Gtk.StateFlags.NORMAL)
    parts = []
    for x, y in ((a.red, b.red), (a.green, b.green), (a.blue, b.blue)):
        parts.append(max(0, min(255, int(round((x + (y - x) * amount) * 255)))))
    return "#%02x%02x%02x" % tuple(parts)


def _blend_rgba(a, b, t):
    """Mix two Gdk.RGBA colours; t is the share of b. Result is opaque."""
    out = Gdk.RGBA()
    out.red = a.red + (b.red - a.red) * t
    out.green = a.green + (b.green - a.green) * t
    out.blue = a.blue + (b.blue - a.blue) * t
    out.alpha = 1.0
    return out


def _rgba_hex(rgba):
    """Cell renderers parse opaque hex only, so alpha is folded in beforehand."""
    return "#%02x%02x%02x" % (
        max(0, min(255, int(round(rgba.red * 255)))),
        max(0, min(255, int(round(rgba.green * 255)))),
        max(0, min(255, int(round(rgba.blue * 255)))),
    )


# Padding of the step-3 On column, in px. The width gate imports this
# constant, so tuning the value never breaks the gate.
ON_PAD = 20


def _mtime_key(mtime, name, order):
    """Default Custom-tab order: newest first, ties by name, unknown dates last."""
    return (mtime is None, -(mtime or 0.0), name, order)


class ModsView(ModsState):
    nb: Gtk.Notebook

    if TYPE_CHECKING:

        def _click(self, *args: Any, **kwargs: Any) -> Any: ...
        def _toggled(self, *args: Any, **kwargs: Any) -> Any: ...

    def _build(self, key):
        root = vbox(spacing=6)
        root.set_border_width(8)

        search = Gtk.SearchEntry()
        search.set_placeholder_text("Search: tokens, !exclusions, path fragments")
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
            )
        else:
            store = Gtk.ListStore(
                bool, str, str, str, str, int, bool, bool, bool, float, bool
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

        tog = Gtk.CellRendererToggle()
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
        on_col.set_fixed_width(self._on_width(tree, tog))
        on_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        on_col.set_alignment(0.5)
        tree.append_column(on_col)

        nr = StrikeCellRenderer()
        nr.ellipsize = Pango.EllipsizeMode.MIDDLE
        base_title = "Mod folder" if is_tree else "Plugin"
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

        state_box = vbox(spacing=4)
        state_box.set_border_width(12)
        state_box.pack_start(bold("Show state"), False, False, 0)
        filter_box = vbox(spacing=2)
        state_box.pack_start(filter_box, False, False, 0)
        state_box.show_all()
        page["state_box"] = state_box
        page["filter_box"] = filter_box

        tree.connect("button-press-event", self._click, key)
        tree.set_has_tooltip(True)
        if key.startswith("custom"):
            tree.connect("query-tooltip", self._custom_tip, key)
        else:
            tree.connect("query-tooltip", self._base_tip, key)
        root.pack_start(scrolled(tree), True, True, 0)
        root.set_focus_child(tree)
        return page

    def _locked_tint(self, _column, cell, model, it, data):
        """Dim Locked rows the way GTK dims a disabled checkbox.

        Runs as a cell data func after attribute binding on every draw, so the
        tint survives later model writes such as the pending-changes repaint.
        Group rows are skipped: their toggle is hidden, not disabled.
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

    def _row_marker(self, model, it, tree, header, is_tree, key):
        if header:
            name = model.get_value(it, T_NAME if is_tree else L_NAME)
            group = GROUP_BY_TITLE.get(name)
            return ARROW_SHUT if (key, group) in self.collapsed_groups else ARROW_OPEN
        if is_tree and model.iter_has_child(it):
            path = model.get_path(it)
            return ARROW_OPEN if tree.row_expanded(path) else ARROW_SHUT
        return None

    @staticmethod
    def _band_visible(_col, cell, model, it, is_tree):
        """The band cell exists only on rows where the toggle is hidden."""
        show = model.get_value(it, T_SHOW_ON if is_tree else L_SHOW_ON)
        cell.set_property("visible", not show)

    @staticmethod
    def _on_width(tree, tog):
        """Fit the wider of the header text and the checkbox, plus padding."""
        layout = tree.create_pango_layout("On")
        text_w, _h = layout.get_pixel_size()
        _min, nat = tog.get_preferred_width(tree)
        return max(text_w, nat or 18) + ON_PAD

    def _name_state(self, column, cell, model, it, data):
        is_tree, tree, key = data
        header = model.get_value(it, T_HEADER if is_tree else L_HEADER)
        cell.lines = [model.get_value(it, T_NAME if is_tree else L_NAME)]
        cell.bold = bool(header)
        cell.italic = False
        cell.marker = self._row_marker(model, it, tree, header, is_tree, key)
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

    def _open_state_pop(self, key):
        page = self.pages[key]
        anchor = page["state_col"].get_button() or page["tree"]
        pop = page.get("state_pop")
        if pop is None:
            pop = Gtk.Popover.new(anchor)
            pop.set_position(Gtk.PositionType.BOTTOM)
            pop.add(page["state_box"])
            page["state_pop"] = pop
        elif pop.get_relative_to() is not anchor:
            pop.popdown()
            box = page["state_box"]
            parent = box.get_parent()
            if parent is not None:
                parent.remove(box)
            pop = Gtk.Popover.new(anchor)
            pop.set_position(Gtk.PositionType.BOTTOM)
            pop.add(box)
            page["state_pop"] = pop
        pop.popup()

    def _rebuild_state_filter(self, key, page):
        if page["building"]:
            return
        if page["is_tree"]:
            states = sorted({n.state for n in self.nodes.get(key, [])})
        else:
            states = sorted({r["state"] for r in self.rows.get(key, [])})
        if states == page["states_seen"]:
            return
        page["building"] = True
        try:
            previous = self._selected_state(page)
            for child in list(page["filter_box"].get_children()):
                page["filter_box"].remove(child)
            radios = {}
            first = Gtk.RadioButton.new_with_label(None, "All states")
            radios[None] = first
            page["filter_box"].pack_start(first, False, False, 0)
            # A bare GtkSeparator is invisible under several Cinnamon themes,
            # so the rule is painted directly with the theme's border colour.
            rule = Gtk.DrawingArea()
            rule.set_size_request(-1, 1)
            rule.set_hexpand(True)
            rule.set_margin_top(4)
            rule.set_margin_bottom(4)
            rule.connect("draw", self._draw_rule)
            page["filter_box"].pack_start(rule, False, False, 0)
            for state in states:
                radio = Gtk.RadioButton.new_with_label_from_widget(first, state)
                radios[state] = radio
                page["filter_box"].pack_start(radio, False, False, 0)
            if not states:
                page["filter_box"].pack_start(dim("No rows yet."), False, False, 0)
            radios.get(previous, first).set_active(True)
            for widget in radios.values():
                widget.connect("toggled", self._on_state_radio, key)
            page["state_radios"] = radios
            page["filter_box"].show_all()
            page["states_seen"] = states
        finally:
            page["building"] = False

    @staticmethod
    def _draw_rule(widget, cr):
        """Paint a 1px horizontal line using the live theme border colour."""
        ctx = widget.get_style_context()
        found, color = ctx.lookup_color("borders")
        if not found or color.alpha <= 0.01:
            found, color = ctx.lookup_color("theme_fg_color")
            if found:
                color.alpha = 0.28
        if not found:
            color = Gdk.RGBA()
            color.parse(C["border"])
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.rectangle(0, 0, widget.get_allocation().width, 1)
        cr.fill()
        return False

    def _on_state_radio(self, widget, key):
        if widget.get_active():
            self._invalidate(key)

    def _selected_state(self, page):
        """None means the default 'All states' radio is active."""
        for state, widget in (page.get("state_radios") or {}).items():
            if widget.get_active():
                return state
        return None

    def _state_allowed(self, page, state):
        selected = self._selected_state(page)
        return True if selected is None else state == selected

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

    def _custom_tip(self, tree, x, y, _kb, tip, key):
        """Explain the default date order without a third column."""
        bx, by = tree.convert_widget_to_bin_window_coords(x, y)
        found = tree.get_path_at_pos(bx, by)
        if not found:
            return False
        page = self.pages[key]
        store = page["store"]
        it = store.get_iter(found[0])
        if page["is_tree"]:
            if store.get_value(it, T_HEADER):
                return False
            node = page["by_key"].get(store.get_value(it, T_KEY))
            mtime = getattr(node, "mtime", None)
        else:
            if store.get_value(it, L_HEADER):
                return False
            i = store.get_value(it, L_IDX)
            rows = self.rows.get(key, [])
            mtime = rows[i].get("mtime") if 0 <= i < len(rows) else None
        text = (
            "Modified: " + time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))
            if mtime
            else "Modified: unknown"
        )
        tip.set_text(text)
        tree.set_tooltip_row(tip, found[0])
        return True

    def _base_tip(self, tree, x, y, _kb, tip, key):
        """MOVED rows name the rule file that relocated them to the tail."""
        bx, by = tree.convert_widget_to_bin_window_coords(x, y)
        found = tree.get_path_at_pos(bx, by)
        if not found:
            return False
        row = self._row(key, tree.get_model().get_iter(found[0]))
        if row is None:
            return False
        if isinstance(row, dict):
            state, rule = row["state"], row.get("moved_rule")
        else:
            state, rule = row.state, getattr(row, "moved_rule", None)
        if state != "Moved":
            return False
        tip.set_text(
            "Moved to the end of the load order by [NearEnd] in %s. "
            "The entry is active at the tail, so its checkbox stays on."
            % (rule or "a per-pack rule file")
        )
        tree.set_tooltip_row(tip, found[0])
        return True

    def _cycle_name_sort(self, key):
        sort = self.pages[key]["sort"]
        if sort["key"] != "name":
            sort["key"], sort["desc"] = "name", False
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

    def _group_skin(self, page):
        """Group band and text derived from the live system theme.

        Cell renderers cannot use CSS, and the bundled palette is fixed for a dark
        theme, which left a mid-grey band with unreadable text on Mint-X. Mixing
        the theme's own base and foreground keeps the band subtle and the label
        contrasty on any theme; the New group borrows the selection hue so it
        still reads as the fresh batch.
        """
        fallback = (C["muted"], C["card_hover"], C["card_hover"])
        tree = page.get("tree")
        if tree is None:
            return fallback
        ctx = tree.get_style_context()
        ok_base, base = ctx.lookup_color("theme_base_color")
        ok_fore, fore = ctx.lookup_color("theme_fg_color")
        if not (ok_base and ok_fore):
            return fallback
        ok_sel, sel = ctx.lookup_color("theme_selected_bg_color")
        plain = _blend_rgba(base, fore, 0.07)
        fresh = _blend_rgba(base, sel, 0.16) if ok_sel else plain
        label = _blend_rgba(fore, base, 0.28)
        return (_rgba_hex(label), _rgba_hex(fresh), _rgba_hex(plain))

    def _render_tree(self, key, page):
        tree = page["tree"]
        store = page["store"]
        scroll = tree.get_vadjustment().get_value()
        expanded = []
        tree.map_expanded_rows(
            lambda _t, path, acc: acc.append(path.to_string()), expanded
        )
        first_render = not page.get("rendered")

        nodes = self.nodes.get(key, [])
        refs = {}
        if not nodes:
            tree.freeze_child_notify()
            try:
                store.clear()
            finally:
                tree.thaw_child_notify()
            page["row_refs"] = refs
            page["has_expandable"] = False
            tree.set_level_indentation(0)
            page["rendered"] = True
            return 0
        keep = self._visible_keys(key, page)
        skin_fg, band_new, band_old = self._group_skin(page)
        shown = 0
        first_real = []
        has_expandable = False
        has_hierarchy = False

        def emit(node, parent_iter):
            nonlocal shown, has_expandable, has_hierarchy
            if node.key not in keep:
                return
            fg, bg = self._node_colors(node)
            weight = Pango.Weight.BOLD if node.is_root else Pango.Weight.NORMAL
            it = store.append(
                parent_iter,
                [
                    node.label,
                    weight,
                    node.enabled,
                    node.mixed,
                    node.state,
                    fg,
                    bg,
                    node.key,
                    node.raw,
                    node.kind or "",
                    node.is_root,
                    not getattr(node, "locked", False),
                    True,
                    0.0,
                    False,
                ],
            )
            refs[node.key] = Gtk.TreeRowReference.new(store, store.get_path(it))
            shown += 1
            if parent_iter is None and not first_real:
                first_real.append(store.get_path(it).to_string())
            for child in sorted(node.children.values(), key=lambda n: n.order):
                emit(child, it)
            if store.iter_has_child(it):
                has_hierarchy = True
                has_expandable = True

        roots = [n for n in nodes if n.is_root]
        sort = page["sort"]
        if sort["key"] == "name":
            roots.sort(key=lambda n: n.label.lower(), reverse=sort["desc"])
        elif sort["key"] == "state":
            roots.sort(key=lambda n: n.state.lower(), reverse=sort["desc"])
        elif key == "custom_paths":
            roots.sort(
                key=lambda n: _mtime_key(
                    getattr(n, "mtime", None), n.label.lower(), n.order
                )
            )
        else:
            roots.sort(key=lambda n: n.order)
        grouped = bool(self.fresh_paths) and key == "custom_paths"
        if grouped:
            roots.sort(key=lambda n: 0 if self._group_of(key, n) == GROUP_NEW else 1)

        tree.freeze_child_notify()
        try:
            store.clear()
            group = None
            for node in roots:
                want = self._group_of(key, node) if grouped else None
                if grouped and want is not None and want != group:
                    group = want
                    total = sum(1 for n in roots if self._group_of(key, n) == want)
                    band = band_new if want == GROUP_NEW else band_old
                    store.append(
                        None,
                        [
                            GROUP_TITLE[want],
                            Pango.Weight.BOLD,
                            False,
                            False,
                            "%d mods" % total,
                            skin_fg,
                            band,
                            "",
                            "",
                            "",
                            True,
                            False,
                            False,
                            0.0,
                            True,
                        ],
                    )
                    has_expandable = True
                if (key, want) in self.collapsed_groups:
                    continue
                emit(node, None)
            for text in expanded:
                tree.expand_row(Gtk.TreePath.new_from_string(text), False)
            if not expanded and first_render and first_real:
                tree.expand_row(Gtk.TreePath.new_from_string(first_real[0]), False)
        finally:
            tree.thaw_child_notify()
        page["row_refs"] = refs
        page["has_expandable"] = has_expandable
        tree.set_level_indentation(MARKER_WIDTH if has_hierarchy else 0)
        page["rendered"] = True
        self._restore_view(tree, scroll)
        return shown

    def _render_list(self, key, page):
        tree = page["tree"]
        store = page["store"]
        scroll = tree.get_vadjustment().get_value()
        visible = self._visible_indices(key, page)
        rows = list(enumerate(self.rows.get(key, [])))
        grouped = bool(self.fresh_plugins) and key == "custom_plugins"
        sort = page["sort"]
        if sort["key"]:
            field = "name" if sort["key"] == "name" else "state"
            rows.sort(key=lambda pair: pair[1][field].lower(), reverse=sort["desc"])
        elif key == "custom_plugins":
            rows.sort(
                key=lambda pair: _mtime_key(
                    pair[1].get("mtime"), pair[1]["name"].lower(), pair[0]
                )
            )
        if grouped:
            rows.sort(
                key=lambda pair: 0 if self._group_of(key, pair[1]) == GROUP_NEW else 1
            )
        skin_fg, band_new, band_old = self._group_skin(page)
        refs = {}
        has_expandable = False
        tree.freeze_child_notify()
        try:
            store.clear()
            group = None
            for i, r in rows:
                want = self._group_of(key, r) if grouped else None
                if grouped and want is not None and want != group:
                    group = want
                    total = sum(1 for _i, x in rows if self._group_of(key, x) == want)
                    band = band_new if want == GROUP_NEW else band_old
                    store.append(
                        [
                            False,
                            GROUP_TITLE[want],
                            "%d mods" % total,
                            skin_fg,
                            band,
                            -1,
                            False,
                            False,
                            False,
                            0.0,
                            True,
                        ]
                    )
                    has_expandable = True
                if (key, want) in self.collapsed_groups:
                    continue
                if i not in visible:
                    continue
                fg, bg = self._plugin_colors(r)
                it = store.append(
                    [
                        r["enabled"],
                        r["name"],
                        r["state"],
                        fg,
                        bg,
                        i,
                        r.get("act", True),
                        False,
                        True,
                        0.0,
                        False,
                    ]
                )
                refs[i] = Gtk.TreeRowReference.new(store, store.get_path(it))
        finally:
            tree.thaw_child_notify()
        page["row_refs"] = refs
        page["has_expandable"] = has_expandable
        page["rendered"] = True
        self._restore_view(tree, scroll)
        return len(refs)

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
