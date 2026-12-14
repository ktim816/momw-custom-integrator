"""ModsView state-filter mixin: the State popover and filter rebuild."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.screens.mods_state import L_FG
from gui.screens.mods_state import T_FG
from gui.widgets import dim
from gui.widgets_popover import popover_separator

from gui.screens.mods_view_util import ON_PAD


class ModsViewState:
    @staticmethod
    def _on_state(_col, cell, model, it, is_tree):
        """Hand the toggle the row's state hue so its hover/selection band and
        Locked cross tint follow the same colour as the rest of the row."""
        cell.row_hue = model.get_value(it, T_FG if is_tree else L_FG) or None

    @staticmethod
    def _on_width(tree, tog):
        """Fit the wider of the header text and the checkbox, plus padding."""
        layout = tree.create_pango_layout("On")
        text_w, _h = layout.get_pixel_size()
        _min, nat = tog.get_preferred_width(tree)
        return max(text_w, nat or 18) + ON_PAD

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
            page["filter_box"].pack_start(popover_separator(), False, False, 0)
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
