"""Flag dialogs shown right before running umo or momw-configurator.

Flags are read from the tool's local --help ONCE per process (brief 61 owner
rework 12-13): the first open runs it, the result is session-cached until
restart, and there is no refresh button. The grid shows the app's usage
whitelist (settings owns the constants), long options only. A shown flag with no
upstream help stays visible but disabled. Nothing is persisted to disk.
"""

import os
import threading

import gi

gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from gui.widgets import (
    SEPARATOR_GAP,
    bold,
    button,
    dim,
    popover_box,
    popover_list_provider,
    popover_separator,
    vbox,
)
from momw_integrator import custom_scan, momw_api, tool_flags, umo_mods
from momw_integrator.settings import (
    DEFAULT_FLAGS,
    UMO_DEFAULT_FLAGS,
    UMO_DEFAULT_VALUES,
)

_TOOL_LABELS = {"umo": "umo", "configurator": "momw-configurator"}
_RETRY_TIP = "Retry reading the tool binary"

# Presentation only (brief 33, owner-approved usefulness order): these lists
# rank the known keys; unknown upstream keys follow in upstream order.
# Membership is the app's usage whitelist (tool_flags.shown_flags), so a ranked
# key outside the whitelist simply never appears.
CONFIGURATOR_FLAG_ORDER = (
    "verbose", "run-validator", "run-navmeshtool", "no-delta-plugin",
    "no-lightfixes", "no-gocoverify", "no-settings-cfg", "no-shaders-yaml",
    "enlightened-flames", "skip-enlightened-flames", "only-tools", "dev",
    "no-umo", "beta",
)
UMO_FLAG_ORDER = (
    "verbose", "sync", "no-notifications", "nexus-premium", "no-nexus-premium",
    "download-only", "skip-momw", "no-presynced", "use-dev-mods",
    "keep-nexus-cache", "no-gui", "beta", "enable-cleanup",
    "enable-postprocessing",
)
UMO_VALUE_ORDER = (
    "threads", "limit-speed", "subset", "skip", "skip-tags", "momw-url",
)

# Value options that take comma-separated mod folder names and offer
# case-insensitive folder completion (owner 12-13).
_FOLDER_VALUES = ("subset", "skip")


def _order_flags(names, order, locked):
    """Three-key sort: locked first (ordinary rows, no separate section),
    the usefulness list within each group, unknown keys last in upstream
    order. Never drops a key."""
    rank = {k: i for i, k in enumerate(order)}
    upstream = {k: i for i, k in enumerate(names)}
    return sorted(
        names,
        key=lambda k: (k not in locked, rank.get(k, len(rank)), upstream[k]),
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


class _SwitchDialog(Gtk.Dialog):
    def __init__(self, app, pack, title, hint, run_label="Run"):
        super().__init__(title=title + " - " + pack, transient_for=app.win, modal=True)
        self.app, self.pack = app, pack
        self.set_default_size(470, 540)
        close = self.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_tooltip_text("Keep the flag changes but run nothing")
        self._run_btn = self.add_button(run_label, Gtk.ResponseType.OK)
        self._run_btn.get_style_context().add_class("suggested-action")
        self._run_btn.set_tooltip_text("Run the command below in your own terminal")
        self._updating = False
        self._filled = False
        self._pending = False
        self.body = vbox(spacing=10)

        # Window header: the close cross right (brief 61 owner rework removed the
        # refresh icon - flags read once per process, no refresh button).
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title(title)
        hb.set_subtitle(pack)
        self.set_titlebar(hb)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        area.pack_start(dim(hint, wrap=True), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_shadow_type(Gtk.ShadowType.NONE)
        sw.set_vexpand(True)
        sw.add(self.body)
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self._stack.add_named(sw, "content")
        loading = vbox(spacing=12)
        loading.set_halign(Gtk.Align.CENTER)
        loading.set_valign(Gtk.Align.CENTER)
        self._spin = Gtk.Spinner()
        self._spin.set_size_request(36, 36)
        self._spin.set_halign(Gtk.Align.CENTER)
        loading.pack_start(self._spin, False, False, 0)
        self._note = dim("", wrap=True)
        self._note.set_halign(Gtk.Align.CENTER)
        loading.pack_start(self._note, False, False, 0)
        self._retry = button(
            "Retry", self._on_retry, tip=_RETRY_TIP
        )
        self._retry.set_halign(Gtk.Align.CENTER)
        self._retry.set_no_show_all(True)
        self._retry.hide()
        loading.pack_start(self._retry, False, False, 0)
        self._stack.add_named(loading, "loading")
        # GtkStack ignores a visible-child name while the child is unshown;
        # show the pages first (the dialog itself is not on screen yet).
        self._stack.show_all()
        self._stack.set_visible_child_name("content")
        area.pack_start(self._stack, True, True, 0)
        self._reset_btn = button(
            "Reset to defaults",
            self._reset,
            tip="Restore the upstream defaults for this pack",
        )
        area.pack_start(self._reset_btn, False, False, 0)
        self.connect("destroy", self._on_destroy)

    def _pack_preview(self):
        """The shared 'Resulting command' footer; _preview is per-subclass."""
        self.body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP)
        self.body.pack_start(bold("Resulting command"), False, False, 0)
        self.preview = dim("", wrap=True)
        self.body.pack_start(self.preview, False, False, 0)
        self._preview()

    # ---------- catalog resolution: once-per-process ----------

    def _resolve(self, tool):
        """Brief 61 owner rework 12-13: the local --help runs once per process
        (tool_flags session cache); later opens answer from it, no refresh. A
        warm cache renders immediately with NO loading spinner and NO "Flag
        catalog ready" progress notification (owner 12-13)."""
        self._tool = tool
        self._flags = None
        self._empty_help = []
        cached = tool_flags.cached(tool)
        if cached is not None:
            self._flags = cached
            self._empty_help = tool_flags.empty_help_flags(cached, tool)
            self._fill()
            self._end_pending()
            return
        self._start_fetch()

    def _start_fetch(self):
        self.app._flags_gen += 1
        gen = self.app._flags_gen
        self._pending = True
        text = "Reading the %s flag catalog..." % _TOOL_LABELS[self._tool]
        self._note.set_text(text)
        if self.app.flag_note_free():
            self.app._job_note(text, None)
        self._retry.hide()
        self._spin.show()
        self._spin.start()
        self._stack.set_visible_child_name("loading")
        self._reset_btn.set_sensitive(False)
        self._run_btn.set_sensitive(False)
        binary = self.app.tools.get(self._tool)

        def work():
            error, retryable, flags = "", False, None
            try:
                flags = tool_flags.read(self._tool, binary=binary)
            except tool_flags.BinaryError as exc:
                error, retryable = momw_api.brief_error(exc), True
            except Exception as exc:
                error = momw_api.brief_error(exc)
            finally:
                GLib.idle_add(self._fetch_done, gen, error, retryable, flags)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_done(self, gen, error, retryable, flags):
        if gen != self.app._flags_gen:
            return False
        if self.app.flag_note_free():
            self.app._catalog_say("")
            if error:
                self.app._finish_progress(
                    "Flag catalog failed: " + error, "error"
                )
            else:
                self.app._finish_progress("Flag catalog ready.")
        if error:
            self._fail(error, retryable)
        else:
            self._flags = flags
            self._empty_help = tool_flags.empty_help_flags(flags, self._tool)
            if self._empty_help:
                self.app.say(
                    "No upstream help for flag(s), shown disabled: "
                    + ", ".join("--" + f for f in self._empty_help), "warn"
                )
            self._fill()
            self._end_pending()
        return False

    def _on_retry(self, *_):
        # Only offered for a missing/unreadable binary; re-run the local --help.
        self._start_fetch()

    def _end_pending(self):
        self._pending = False
        self._spin.stop()
        self._stack.set_visible_child_name("content")
        self._reset_btn.set_sensitive(True)
        self._sync_run()

    def _fail(self, reason, retryable=False):
        """Stay on the loading page with a reason; Retry only for a
        missing/unreadable binary. Reset and Run stay blocked unresolved."""
        self._pending = False
        self._spin.stop()
        self._spin.hide()
        self._note.set_text(reason)
        if retryable:
            self._retry.show()
        else:
            self._retry.hide()
        self._stack.set_visible_child_name("loading")

    def _on_destroy(self, *_):
        self.app._flags_gen += 1

    def _fill(self):
        if self._filled:
            return
        self._filled = True
        self._build_body()
        # Rows packed after the dialog's show_all (cold fetch, forced refresh)
        # are unmapped until shown explicitly.
        self.body.show_all()

    def _build_body(self):
        raise NotImplementedError

    # ---------- rows ----------

    def _switch_grid(self, tool, command, current, on_change, order, locked=None,
                     exclusive=()):
        """Switch rows from the once-per-process --help result (self._flags).

        Membership is the app's usage whitelist (tool_flags.shown_flags, settings
        owns the constants). A shown flag with no upstream help stays VISIBLE but
        disabled with a "no upstream help" tooltip (never hidden, never cut).
        Long options only. Order from the UI usefulness list (locked first,
        unknown upstream keys last). Mutually exclusive pairs turn the partner off.

        Locked flags (owned by a global setting) are ordinary rows at the front:
        insensitive, "Controlled by List Source" tooltip, value from the global
        setting. The description label wraps, left-aligned, never ellipsized;
        the tooltip carries the full help.
        """
        locked = locked or {}
        live = (self._flags or {}).get(command) or {}
        show = tool_flags.shown_flags(tool)
        names = [f for f, info in live.items() if info.get("switch") and f in show]
        names = _order_flags(names, order, locked)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        switches = {}
        for i, flag in enumerate(names):
            help_text = (live.get(flag) or {}).get("help") or ""
            no_help = not help_text
            shown = help_text or "no upstream help"
            col = vbox(spacing=0)
            col.set_hexpand(True)
            col.pack_start(bold("--" + flag), False, False, 0)
            desc = dim(shown, wrap=True)
            desc.set_xalign(0)
            col.pack_start(desc, False, False, 0)
            grid.attach(col, 0, i, 1, 1)
            sw = Gtk.Switch()
            if flag in locked:
                sw.set_active(bool(locked[flag]))
                sw.set_sensitive(False)
                sw.set_tooltip_text("Controlled by List Source")
            else:
                sw.set_active(bool(current.get(flag)))
                sw.set_tooltip_text(
                    "no upstream help (disabled)" if no_help else shown
                )
                if no_help:
                    sw.set_sensitive(False)
                switches[flag] = sw
            sw.set_halign(Gtk.Align.END)
            sw.set_valign(Gtk.Align.CENTER)
            grid.attach(sw, 1, i, 1, 1)
        # Connect after the dict is complete so exclusive partners resolve.
        for flag, sw in switches.items():
            sw.connect(
                "notify::active",
                self._switch_handler(flag, on_change, exclusive, switches),
            )
        return grid, switches

    def _switch_handler(self, flag, on_change, exclusive, switches):
        """Wrap on_change: turning a flag on turns its exclusive partner off."""
        def handler(sw, *_):
            if self._updating:
                return
            if sw.get_active():
                for a, b in exclusive:
                    partner = b if a == flag else (a if b == flag else None)
                    if partner and switches.get(partner) is not None \
                            and switches[partner].get_active():
                        self._updating = True
                        switches[partner].set_active(False)
                        self._updating = False
            on_change(sw)
        return handler

    def _reset(self, *_):
        raise NotImplementedError


class UmoFlagsDialog(_SwitchDialog):
    def __init__(self, app, pack, action="Install"):
        super().__init__(
            app,
            pack,
            action + " flags (umo install)",
            "Long options only - upstream short flags collide. "
            "Empty value fields are omitted. Press Run to execute.",
            run_label="Run",
        )
        self.switches = {}
        self.entries = {}
        beta_on = bool(app.settings["use_beta_site"])
        # beta/sync are owned by the global site switch. beta ON forces sync ON.
        self._locked = {"beta": beta_on}
        if beta_on:
            self._locked["sync"] = True
        self._resolve("umo")
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

    def _build_body(self):
        grid, self.switches = self._switch_grid(
            "umo",
            "install",
            self.app.settings.umo_flags(self.pack),
            self._changed,
            UMO_FLAG_ORDER,
            locked=self._locked,
        )
        self.body.pack_start(grid, False, False, 0)
        self.body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP)
        self.body.pack_start(bold("Value options"), False, False, 0)

        live = (self._flags or {}).get("install") or {}
        self.entries = {}
        self._folder_comps = {}
        vgrid = Gtk.Grid(row_spacing=8, column_spacing=12)
        current = self.app.settings.umo_values(self.pack)
        # Value options are the usage whitelist (UMO_DEFAULT_VALUES); an
        # empty-help one stays visible but disabled with a "no upstream help"
        # tooltip (never hidden, never cut).
        value_names = _order_flags(
            [k for k, info in live.items()
             if not info.get("switch") and k in UMO_DEFAULT_VALUES],
            UMO_VALUE_ORDER,
            {},
        )
        for i, key in enumerate(value_names):
            help_text = (live.get(key) or {}).get("help") or ""
            no_help = not help_text
            shown = help_text or "no upstream help"
            col = vbox(spacing=0)
            # Left column hugs its longest line; the entry takes the rest of the
            # row so the fields run flush from the text to the right edge
            # (owner 12-14). max_width_chars keeps a long upstream help from
            # eating the row and squeezing the entry again.
            col.set_hexpand(False)
            col.pack_start(bold("--" + key), False, False, 0)
            desc = dim(shown, wrap=True)
            desc.set_xalign(0)
            desc.set_max_width_chars(30)
            col.pack_start(desc, False, False, 0)
            vgrid.attach(col, 0, i, 1, 1)
            entry = Gtk.Entry()
            entry.set_text(current.get(key, ""))
            entry.set_width_chars(14)
            entry.set_hexpand(True)
            entry.set_valign(Gtk.Align.CENTER)
            entry.set_tooltip_text(
                "no upstream help (disabled)" if no_help else shown
            )
            if no_help:
                entry.set_sensitive(False)
            if key in _FOLDER_VALUES and not no_help:
                self._attach_folder_completion(entry)
            entry.connect("changed", self._changed)
            self.entries[key] = entry
            vgrid.attach(entry, 1, i, 1, 1)
        self.body.pack_start(vgrid, False, False, 0)
        self._pack_preview()
        self._sync_run()

    def _folder_choices(self):
        """Mod folder names for --subset/--skip completion: the momw cache dirs,
        falling back to the disk scan when the cache is empty/unavailable."""
        try:
            res = umo_mods.query(self.app.tools.get("umo"), self.pack)
            dirs = sorted(res["by_dir"])
            if dirs:
                return dirs
        except Exception:
            pass
        mods_dir = self.app.settings["mods_dir"]
        if not mods_dir:
            return []
        if self.pack == "custom":
            roots = custom_scan.mod_dirs(mods_dir)
        else:
            root = os.path.join(mods_dir, self.pack)
            roots = []
            if os.path.isdir(root):
                for cat in os.scandir(root):
                    if cat.is_dir():
                        roots += [m.path for m in os.scandir(cat.path)
                                  if m.is_dir()]
        return sorted({os.path.basename(p) for p in roots})

    def _attach_folder_completion(self, entry):
        """Checkbox folder picker in a Gtk.Popover (owner 12-14): the entry is a
        read-only open/close trigger; a SearchEntry filters by substring and a
        Gtk.Stack splits Checked/Unchecked CheckButton pages. Selection can only
        hold known folders, so there is no error highlight and no Run block."""
        comp = _FolderCompletion(entry, self._folder_choices())
        self._folder_comps[entry] = comp
        # Only one folder popover at a time: opening one closes the others
        # (owner 12-14), so subset and skip cannot both stay open.
        comp.popover.connect("show", lambda *_: self._close_other_pops(comp))

    def _close_other_pops(self, keep):
        for comp in self._folder_comps.values():
            if comp is not keep and comp.popover.get_visible():
                comp.popover.popdown()

    def _sync_run(self):
        """Run is blocked only while the flag catalog is unresolved; checkbox
        selection cannot produce an unknown folder (owner 12-14)."""
        self._run_btn.set_sensitive(not self._pending)

    def _changed(self, *_):
        if self._updating:
            return
        self._updating = True
        try:
            for flag, sw in self.switches.items():
                self.app.settings.set_umo_flag(self.pack, flag, sw.get_active())
            fresh = self.app.settings.umo_flags(self.pack)
            for flag, sw in self.switches.items():
                if sw.get_active() != fresh.get(flag, False):
                    sw.set_active(fresh.get(flag, False))
            for key, entry in self.entries.items():
                self.app.settings.set_umo_value(self.pack, key, entry.get_text())
        finally:
            self._updating = False
        self._preview()

    def _preview(self):
        self.preview.set_text(self.app.umo_command("install", self.pack))

    def _reset(self, *_):
        self._updating = True
        for flag, sw in self.switches.items():
            sw.set_active(UMO_DEFAULT_FLAGS.get(flag, False))
        for key, entry in self.entries.items():
            entry.set_text(UMO_DEFAULT_VALUES.get(key, ""))
        self._updating = False
        self._changed()


class ConfiguratorFlagsDialog(_SwitchDialog):
    def __init__(self, app, pack, baseline=False):
        self._baseline = bool(baseline)
        if baseline:
            title = "Refresh flags (momw-configurator)"
            hint = (
                "Baseline run: --no-customizations is fixed on below. Tool paths "
                "from the tools pack are injected automatically. Press Run to "
                "execute."
            )
        else:
            title = "Rebuild flags (momw-configurator)"
            hint = (
                "Sorting on step 3 before this run is recommended, not required. "
                "Tool paths from the tools pack are injected automatically. "
                "Press Run to execute."
            )
        super().__init__(app, pack, title, hint, run_label="Run")
        self.switches = {}
        self._locked = {"beta": bool(app.settings["use_beta_site"])}
        self._resolve("configurator")
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

    def _build_body(self):
        if self._baseline:
            pin = Gtk.Grid(row_spacing=8, column_spacing=12)
            col = vbox(spacing=0)
            col.set_hexpand(True)
            col.pack_start(bold("--no-customizations"), False, False, 0)
            col.pack_start(
                dim(
                    "Fixed on: the baseline run ignores customizations so the "
                    "clean pack order can be captured.",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            pin.attach(col, 0, 0, 1, 1)
            fixed = Gtk.Switch()
            fixed.set_active(True)
            fixed.set_sensitive(False)
            fixed.set_halign(Gtk.Align.END)
            fixed.set_valign(Gtk.Align.CENTER)
            fixed.set_tooltip_text(
                "Always on for Refresh Baseline; clearing it would turn the "
                "baseline into a full run"
            )
            pin.attach(fixed, 1, 0, 1, 1)
            self.body.pack_start(pin, False, False, 0)
        current = (
            self.app.settings.refresh_flags(self.pack)
            if self._baseline
            else self.app.settings.flags(self.pack)
        )
        grid, self.switches = self._switch_grid(
            "configurator",
            "config",
            current,
            self._changed,
            CONFIGURATOR_FLAG_ORDER,
            locked=self._locked,
            exclusive=tool_flags.CONFIGURATOR_EXCLUSIVE,
        )
        self.body.pack_start(grid, False, False, 0)
        self._pack_preview()

    def _changed(self, *_):
        store = (
            self.app.settings.set_refresh_flag
            if self._baseline
            else self.app.settings.set_flag
        )
        for flag, sw in self.switches.items():
            store(self.pack, flag, sw.get_active())
        self._preview()

    def _preview(self):
        self.preview.set_text(
            self.app.configurator_command(self.pack, baseline_refresh=self._baseline)
        )

    def _reset(self, *_):
        defaults = (
            self.app.settings.refresh_defaults() if self._baseline else DEFAULT_FLAGS
        )
        for flag, sw in self.switches.items():
            sw.set_active(defaults.get(flag, False))
