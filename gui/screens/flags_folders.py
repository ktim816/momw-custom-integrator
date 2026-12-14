"""Checkbox folder picker for umo --subset/--skip (owner 12-14).

Split out of gui/screens/flags.py (brief 01 B).
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from gui.widgets import dim
from gui.widgets_popover import (
    popover_box,
    popover_list_provider,
    popover_separator,
)


class _FolderCompletion:
    """Checkbox folder picker for a --subset/--skip value (owner 12-14).

    The value entry is a read-only trigger that only opens/closes the popover.
    Inside: a SearchEntry (case-insensitive substring) over a plain Gtk.ListBox
    of CheckButton rows. Checked rows sort to the top, but only when the popover
    is (re)opened; a padded separator divides the checked and unchecked groups.
    Selection can only contain known folders, so there is no error highlight and
    no Run block. The popover uses the app's burger chrome (popover_box).
    """

    def __init__(self, entry, choices):
        self.entry = entry
        self.choices = choices
        initial = {t.strip() for t in entry.get_text().split(",") if t.strip()}
        self._selected = [n for n in choices if n in initial]
        self._order = list(choices)
        entry.set_editable(False)
        entry.set_tooltip_text("Click to choose folders")
        self.popover = Gtk.Popover.new(entry)
        self.popover.set_position(Gtk.PositionType.BOTTOM)
        # Modal so the popover takes its own grab: the modal dialog's grab would
        # otherwise block focusing the search entry inside this separate window
        # (owner 12-14). Outside click / Escape dismiss it.
        self.popover.set_modal(True)
        outer = popover_box()
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Filter folders…")
        # Fixed 320px width on the search and the message keeps the popover
        # width constant even when the list is hidden at zero matches.
        self.search.set_size_request(320, -1)
        outer.pack_start(self.search, False, False, 0)
        self._empty = dim("", wrap=True)
        self._empty.set_xalign(0)
        self._empty.set_size_request(320, -1)
        self._empty.set_margin_top(6)
        self._empty.set_no_show_all(True)
        self._empty.hide()
        outer.pack_start(self._empty, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_max_content_height(260)
        sw.set_propagate_natural_height(True)
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._row_provider = popover_list_provider()
        self.listbox.connect("row-activated", self._on_row_activated)
        sw.add(self.listbox)
        self._sw = sw
        # Fixed list width so the popover does not float while typing
        # (owner 12-14); long names ellipsize inside the rows.
        sw.set_size_request(320, -1)
        sw.set_min_content_width(320)
        sw.set_max_content_width(320)
        sw.set_propagate_natural_width(False)
        sw.set_min_content_height(0)
        sw.set_margin_top(6)
        outer.pack_start(sw, True, True, 0)
        self.popover.add(outer)
        outer.show_all()
        sw.show_all()
        self.buttons = {}
        self._rows = {}
        for name in choices:
            self._make_row(name)
        self._sep = Gtk.ListBoxRow()
        self._sep.set_selectable(False)
        self._sep.set_activatable(False)
        self._sep.add(popover_separator())
        self._build_list()
        self._sync_entry()
        self.search.connect("changed", self._on_search)
        entry.connect("button-press-event", self._on_entry_click)
        entry.connect("key-press-event", self._on_key)
        self.popover.connect("key-press-event", self._on_key)
        # Focus the search once the popover is mapped and its grab settled
        # (owner 12-14); grabbing inside the map signal itself is too early.
        self.popover.connect(
            "map", lambda *_: GLib.idle_add(self._focus_search)
        )
        entry.connect("focus-out-event", self._on_focus_out)

    def _make_row(self, name):
        cb = Gtk.CheckButton(label=name)
        cb.set_active(name in self._selected)
        cb.connect("toggled", self._on_toggled, name)
        label = cb.get_child()
        label.set_xalign(0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        # Tooltip only when the name actually got ellipsized (owner 12-14).
        label.connect("size-allocate", self._on_label_alloc, cb, name)
        self.buttons[name] = cb
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.get_style_context().add_class("folder-row")
        # GTK3 providers do not cascade from the ListBox to its rows;
        # attach per row so the burger metrics actually apply.
        row.get_style_context().add_provider(
            self._row_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        # The check-indicator rule targets a sub-node of the CheckButton;
        # GTK3 providers do not cascade, so attach on the button too.
        cb.get_style_context().add_provider(
            self._row_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        row.add(cb)
        self._rows[name] = row

    def set_choices(self, names):
        """Swap in a new folder list without losing the entry's selection.

        The momw cache index arrives in the background (owner 12-14 follow-up):
        the picker first shows the instant disk-scan list, then upgrades to the
        cache dirs. Rows rebuild exactly as on open; a selected name absent
        from the new list drops out, since selection can only hold known folders.
        """
        names = list(names)
        if names == self.choices:
            return
        keep = {t.strip() for t in self.entry.get_text().split(",") if t.strip()}
        self.choices = names
        self._selected = [n for n in names if n in keep]
        self._order = list(names)
        self.buttons = {}
        self._rows = {}
        for name in names:
            self._make_row(name)
        self._build_list()
        self._sync_entry()

    def _build_list(self):
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        checked = [n for n in self._order if self.buttons[n].get_active()]
        unchecked = [n for n in self._order if not self.buttons[n].get_active()]
        for name in checked:
            self.listbox.add(self._rows[name])
        if checked and unchecked:
            self.listbox.add(self._sep)
        for name in unchecked:
            self.listbox.add(self._rows[name])
        self.listbox.show_all()
        self._apply_filter()

    def _on_label_alloc(self, label, _alloc, cb, name):
        layout = label.get_layout()
        ellipsized = layout is not None and layout.is_ellipsized()
        cb.set_tooltip_text(name if ellipsized else None)

    def _on_row_activated(self, _lb, row):
        for name, r in self._rows.items():
            if r is row:
                cb = self.buttons[name]
                cb.set_active(not cb.get_active())
                return

    def _on_toggled(self, cb, name):
        # No live reordering: checked rows bubble up only on the next open.
        self._selected = [n for n in self.choices if self.buttons[n].get_active()]
        self._sync_entry()
        self._apply_filter()

    def _sync_entry(self):
        self.entry.set_text(",".join(self._selected))

    def _on_search(self, *_):
        self._apply_filter()

    def _apply_filter(self):
        low = self.search.get_text().casefold()
        vis_checked = vis_unchecked = False
        visible = 0
        for name, row in self._rows.items():
            ok = not low or low in name.casefold()
            row.set_visible(ok)
            if ok:
                visible += 1
                if self.buttons[name].get_active():
                    vis_checked = True
                else:
                    vis_unchecked = True
        self._sep.set_visible(vis_checked and vis_unchecked)
        # Hide the list at zero matches so only the text shows; the fixed 320px
        # width lives on the search and the message too, so hiding the list
        # never changes the popover width (owner 12-14).
        self._sw.set_visible(visible > 0)
        if not self.choices:
            self._empty.set_text("No folder list available for this pack.")
            self._empty.show()
        elif low and not visible:
            self._empty.set_text("No folders match “%s”." % self.search.get_text())
            self._empty.show()
        else:
            self._empty.hide()

    def _on_entry_click(self, *_):
        if self.popover.get_visible():
            self.popover.popdown()
        else:
            self.open()
        return True

    def open(self):
        checked = [n for n in self._order if self.buttons[n].get_active()]
        unchecked = [n for n in self._order if not self.buttons[n].get_active()]
        self._order = checked + unchecked
        self._build_list()
        self.popover.popup()

    def _focus_search(self, tries=0):
        self.search.grab_focus()
        # The modal dialog and the popover race for the grab; retry briefly
        # until the search actually holds focus (owner 12-14).
        if not self.search.has_focus() and tries < 10:
            GLib.timeout_add(30, lambda: self._focus_search(tries + 1))
        return False

    def _on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.popover.popdown()
            return True
        return False

    def _on_focus_out(self, *_):
        GLib.idle_add(self._maybe_close)
        return False

    def _maybe_close(self):
        focus = self.entry.get_toplevel().get_focus()
        if focus is not None and (
            focus is self.entry or self.popover.is_ancestor(focus)
        ):
            return False
        self.popover.popdown()
        return False
