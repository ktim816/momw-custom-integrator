"""Mini-window folder picker for umo --subset/--skip (owner 12-14).

Split out of gui/screens/flags.py (brief 01 B). Reworked from an anchored
Gtk.Popover into a REAL mini-dialog floating CENTERED OVER the flags dialog
(transient_for, CENTER_ON_PARENT, fixed 360x400): native WM decoration and
HeaderBar titlebar cross. Non-modal for the WM (a second modal flickers
Muffin's single-modal dim, probed 12-14); a GTK grab blocks the windows
behind instead. The folder list loads when the mini-window opens, never when
the flags dialog opens.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from gui.icons import decorate_dialog
from gui.widgets import dim, loading_column, vbox
from gui.widgets_popover import popover_list_provider, popover_separator


class _FolderPicker:
    """Checkbox folder mini-dialog for a --subset/--skip value (owner 12-14).

    A real window centered over the flags dialog, smaller than it, with a
    native HeaderBar titlebar (centered flag title + WM close cross) and a
    bottom Close button.
    Non-modal for the WM; a GTK grab blocks input to the windows behind while
    open. The value entry is a read-only trigger that only opens/closes it.
    Inside: a
    SearchEntry (case-insensitive substring) over a plain Gtk.ListBox of
    CheckButton rows. Checked rows sort to the top on every open; a padded
    separator divides the checked and unchecked groups. Selection can only
    contain known folders, so there is no error highlight and no Run block.
    The folder list loads on open through load_choices(done): a pack answers
    from the baseline cards once its umo index resolves, custom first
    refreshes the scan cache like step 3 and calls done later, so a centered
    spinner marks the loading page. done(names, labels) carries the umo
    display names (owner 12-16): rows show the cache name, the value CSV
    keeps the real folders, and a folder outside the cache says so in its
    tooltip. The rows keep the burger-menu metrics and the list slot
    keeps the window background (no white base).
    """

    def __init__(self, entry, title, load_choices, loading_note, parent):
        self.entry = entry
        self.load_choices = load_choices
        self.loading_note = loading_note
        self.choices = []
        self._labels = {}
        self._selected = []
        self._order = []
        entry.set_editable(False)
        entry.set_tooltip_text("Click to choose folders")
        # Non-modal for the WM on purpose: a second modal makes Muffin toggle
        # the single-modal dim of the main window (visible flicker on open and
        # close, probed 12-14). Input blocking is the GTK grab instead, the
        # same mechanism dialog.run() uses.
        self.widget = Gtk.Dialog(
            title=title, transient_for=parent, modal=False
        )
        self.widget.set_default_size(360, 400)
        self.widget.set_resizable(False)
        self.widget.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        self.header = Gtk.HeaderBar()
        self.header.set_show_close_button(True)
        self.header.set_title(title)
        self.widget.set_titlebar(self.header)
        close = self.widget.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_tooltip_text("Keep the selection and close")
        decorate_dialog(self.widget)
        # No run() here: the response signal is the button's only wiring.
        self.widget.connect("response", lambda *_: self.close())
        # The WM cross, Escape and Close mean close, not destroy: the picker
        # instance lives with the flags dialog and reopens with a fresh load.
        self.widget.connect("delete-event", lambda *_: self.close() or True)
        self.widget.connect("key-press-event", self._on_key)
        self.widget.connect("button-press-event", self._on_outside_click)
        area = self.widget.get_content_area()
        area.set_spacing(0)
        area.set_border_width(8)
        # The list slot keeps the window background (no white base, owner).
        # GTK3 providers do not cascade: attach on every painted node.
        self._bg_provider = Gtk.CssProvider()
        self._bg_provider.load_from_data(
            b"scrolledwindow, viewport, list, row {"
            b" background-color: transparent; background-image: none; }"
        )
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Filter folders…")
        # Fixed 320px width on the search and the message keeps the window
        # width constant even when the list is hidden at zero matches.
        self.search.set_size_request(320, -1)
        self.search.set_margin_top(6)
        area.pack_start(self.search, False, False, 0)
        self._empty = dim("", wrap=True)
        self._empty.set_xalign(0)
        self._empty.set_size_request(320, -1)
        self._empty.set_margin_top(6)
        self._empty.set_no_show_all(True)
        self._empty.hide()
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_vexpand(True)
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._row_provider = popover_list_provider()
        self.listbox.connect("row-activated", self._on_row_activated)
        sw.add(self.listbox)
        for w in (sw, sw.get_child(), self.listbox):
            w.get_style_context().add_provider(
                self._bg_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self._sw = sw
        # Fixed list width so the window does not float while typing; long
        # names ellipsize inside the rows.
        sw.set_size_request(320, -1)
        sw.set_min_content_width(320)
        sw.set_max_content_width(320)
        sw.set_propagate_natural_width(False)
        sw.set_min_content_height(0)
        sw.set_margin_top(6)
        # The message lives INSIDE the list page: hiding the list at zero
        # matches must not empty the page, or GtkStack auto-switches away.
        list_page = vbox(spacing=0)
        list_page.pack_start(self._empty, False, False, 0)
        list_page.pack_start(sw, True, True, 0)
        # The list slot doubles as the loading page: a centered spinner with
        # the note while the folders load (owner), never a flashing text line.
        self._list_stack = Gtk.Stack()
        self._list_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self._list_stack.add_named(list_page, "list")
        loading, self._spin, self._load_note = loading_column()
        self._list_stack.add_named(loading, "loading")
        area.pack_start(self._list_stack, True, True, 0)
        self.buttons = {}
        self._rows = {}
        self._sep = Gtk.ListBoxRow()
        self._sep.set_selectable(False)
        self._sep.set_activatable(False)
        self._sep.add(popover_separator())
        self._sep.get_style_context().add_provider(
            self._bg_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.search.connect("changed", self._on_search)
        self.search.connect("key-press-event", self._on_key)
        entry.connect("button-press-event", self._on_entry_click)

    def _make_row(self, name):
        cb = Gtk.CheckButton(label=self._labels.get(name, name))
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
        row.get_style_context().add_provider(
            self._bg_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        # The check-indicator rule targets a sub-node of the CheckButton;
        # GTK3 providers do not cascade, so attach on the button too.
        cb.get_style_context().add_provider(
            self._row_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        row.add(cb)
        self._rows[name] = row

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
        display = self._labels.get(name, name)
        if name not in self._labels:
            # Same fact as the step-3 tables; an ellipsized folder also owes
            # its full name, the value CSV is built from folders.
            tip = "not in umo cache"
            if ellipsized:
                tip = "%s - not in umo cache" % name
            cb.set_tooltip_text(tip)
        else:
            cb.set_tooltip_text(display if ellipsized else None)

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
        if self._list_stack.get_visible_child_name() == "loading":
            return
        low = self.search.get_text().casefold()
        vis_checked = vis_unchecked = False
        visible = 0
        for name, row in self._rows.items():
            ok = not low or low in self._labels.get(name, name).casefold()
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
        # never changes the window width (owner 12-14).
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
        if self.widget.get_visible():
            self.close()
        else:
            self.open()
        return True

    def open(self):
        """Load the folders NOW (not at flags-dialog open) and show the window.

        Until the loader answers, the list slot shows the centered spinner.
        The entry's current CSV survives as the selection; a selected name
        absent from the loaded list drops out, since selection can only hold
        known folders. Checked rows sort first above the separator.
        """
        self.widget.show_all()
        self.widget.present()
        self.widget.grab_add()
        self._load_note.set_text(self.loading_note)
        self._list_stack.set_visible_child_name("loading")
        self._spin.start()
        GLib.idle_add(self._focus_search)
        self.load_choices(self._choices_ready)

    def _choices_ready(self, names, labels=None):
        if not self.widget.get_visible():
            return
        self._spin.stop()
        self._list_stack.set_visible_child_name("list")
        names = list(names)
        self._labels = dict(labels or {})
        keep = {t.strip() for t in self.entry.get_text().split(",") if t.strip()}
        self.choices = names
        self._selected = [n for n in names if n in keep]
        self.buttons = {}
        self._rows = {}
        for name in names:
            self._make_row(name)
        self._order = (
            [n for n in names if n in keep]
            + [n for n in names if n not in keep]
        )
        self._build_list()
        self._sync_entry()

    def close(self, *_):
        self._spin.stop()
        if Gtk.grab_get_current() is self.widget:
            self.widget.grab_remove()
        self.widget.hide()

    def _on_outside_click(self, _widget, event):
        # The grab routes outside clicks here; they dismiss the mini-window
        # like the old popover's outside click.
        w = self.widget.get_allocated_width()
        h = self.widget.get_allocated_height()
        if not (0 <= event.x < w and 0 <= event.y < h):
            self.close()
            return True
        return False

    def _focus_search(self, tries=0):
        self.search.grab_focus()
        # The modal flags dialog and this window race for the grab; retry
        # briefly until the search actually holds focus (owner 12-14).
        if not self.search.has_focus() and tries < 10:
            GLib.timeout_add(30, lambda: self._focus_search(tries + 1))
        return False

    def _on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False
