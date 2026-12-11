"""Flag dialogs shown right before running umo or momw-configurator.

Flags are session-only and lazy (brief 54): a cold open fetches once, the
header Refresh button forces one fetch, and nothing is persisted to disk.
The umo grid offers only the usage whitelist (settings owns the constants).
"""

import threading

from gi.repository import GLib, Gtk

from gui.netwatch import OFF_TIP
from gui.widgets import SEPARATOR_GAP, bold, button, dim, vbox
from momw_integrator import momw_api
from momw_integrator.settings import (
    DEFAULT_FLAGS,
    UMO_DEFAULT_FLAGS,
    UMO_DEFAULT_VALUES,
)

_TOOL_LABELS = {"umo": "umo", "configurator": "momw-configurator"}
_RETRY_TIP = "Fetch the flag catalog again"

# Presentation only (brief 33, owner-approved usefulness order): these lists
# rank the known keys; unknown upstream keys follow in upstream order. For umo
# the membership itself is the usage whitelist (brief 54, owner 12-11), so a
# ranked key outside the whitelist simply never appears.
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

        # Window header (brief 54, owner 12-11): the refresh icon lives in the
        # titlebar left, the close cross right - not in the content header.
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title(title)
        hb.set_subtitle(pack)
        self._refresh_btn = button(
            "", self._on_refresh, tip="Refresh tool flags",
            icon="view-refresh-symbolic",
        )
        hb.pack_start(self._refresh_btn)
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

    # ---------- catalog resolution: loader, fetch ----------

    def _resolve(self, tool):
        """A warm session fills before show_all (no loader flash, no request);
        a cold one shows the centered loader and fetches exactly once."""
        from momw_integrator import tool_flags

        self._tool = tool
        self._forced = False
        if tool_flags.cached(tool) is None:
            self._start_fetch()
        else:
            self._fill()

    def _on_refresh(self, *_):
        """Header refresh: one forced fetch; a click during a fetch is ignored."""
        if self._pending:
            return
        self._start_fetch(force=True)

    def _start_fetch(self, force=False):
        from momw_integrator import tool_flags

        self.app._flags_gen += 1
        gen = self.app._flags_gen
        self._pending = True
        self._forced = force
        text = "Reading the %s flag catalog..." % _TOOL_LABELS[self._tool]
        self._note.set_text(text)
        if self.app.flag_note_free():
            self.app._job_note(text, None)
        self._retry.hide()
        self._refresh_btn.set_sensitive(False)
        self._spin.show()
        self._spin.start()
        self._stack.set_visible_child_name("loading")
        self._reset_btn.set_sensitive(False)
        self._run_btn.set_sensitive(False)

        def work():
            error = ""
            try:
                tool_flags.read(self._tool, force=force)
            except Exception as exc:
                error = momw_api.brief_error(exc)
            finally:
                GLib.idle_add(self._fetch_done, gen, error)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_done(self, gen, error):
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
            self._fail(error)
        else:
            if self._forced and self._filled:
                # A forced refresh may bring a changed catalog: rebuild the
                # rows from the new session flags, keeping the stored choices.
                for child in self.body.get_children():
                    child.destroy()
                self._filled = False
            self._fill()
            self._end_pending()
        return False

    def _on_retry(self, *_):
        if not getattr(self.app, "_net_available", True):
            self.app.say(OFF_TIP, "warn")
            return
        self._on_refresh()

    def refresh_network_gate(self):
        """Retry needs the internet; the reason rides in the tooltip while
        the network is down. App.on_network_change calls this on open dialogs."""
        net = bool(getattr(self.app, "_net_available", True))
        self._retry.set_sensitive(net)
        self._retry.set_tooltip_text(_RETRY_TIP if net else OFF_TIP)

    def _end_pending(self):
        self._pending = False
        self._spin.stop()
        self._stack.set_visible_child_name("content")
        self._reset_btn.set_sensitive(True)
        self._run_btn.set_sensitive(True)
        self._refresh_btn.set_sensitive(True)

    def _fail(self, reason):
        """Stay on the loading page with a reason and Retry, never an empty
        grid; Reset and Run stay blocked while the catalog is unresolved."""
        self._pending = False
        self._spin.stop()
        self._spin.hide()
        self._note.set_text(reason)
        self._retry.show()
        self._refresh_btn.set_sensitive(True)
        self.refresh_network_gate()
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
                     allowed=None):
        """Switch rows: membership from the upstream catalog, intersected with
        the usage whitelist when one is given (brief 54: umo offers only the
        flags the command builder actually passes, superseding brief 33's
        full-catalog membership for umo). Order from the UI usefulness list
        (locked first, unknown upstream keys last). Descriptions ONLY from the
        catalog; no help -> no description line.

        Locked flags (owned by a global setting) are ordinary rows of this
        grid at the front: insensitive, "Controlled by List Source" tooltip,
        value from the global setting, never the per-pack store. Only a
        resolved session is read, so the grid never touches the network.
        """
        locked = locked or {}
        from momw_integrator import tool_flags

        live = tool_flags.cached(tool).get(command) or {}
        # Injected by the command builders themselves, not a user choice.
        hidden = {"no-customizations"}
        names = [
            f for f, info in live.items()
            if info.get("switch") and f not in hidden
            and (allowed is None or f in allowed)
        ]
        names = _order_flags(names, order, locked)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        switches = {}
        for i, flag in enumerate(names):
            help_text = (live.get(flag) or {}).get("help") or ""
            col = vbox(spacing=0)
            col.set_hexpand(True)
            col.pack_start(bold("--" + flag), False, False, 0)
            if help_text:
                col.pack_start(dim(help_text, wrap=True), False, False, 0)
            grid.attach(col, 0, i, 1, 1)
            sw = Gtk.Switch()
            if flag in locked:
                sw.set_active(bool(locked[flag]))
                sw.set_sensitive(False)
                sw.set_tooltip_text("Controlled by List Source")
            else:
                sw.set_active(bool(current.get(flag)))
                sw.set_tooltip_text(help_text)
                sw.connect("notify::active", on_change)
                switches[flag] = sw
            sw.set_halign(Gtk.Align.END)
            sw.set_valign(Gtk.Align.CENTER)
            grid.attach(sw, 1, i, 1, 1)
        return grid, switches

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
            allowed=set(UMO_DEFAULT_FLAGS),
        )
        self.body.pack_start(grid, False, False, 0)
        self.body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP)
        self.body.pack_start(bold("Value options"), False, False, 0)

        from momw_integrator import tool_flags

        live = tool_flags.cached("umo").get("install") or {}
        self.entries = {}
        vgrid = Gtk.Grid(row_spacing=8, column_spacing=12)
        current = self.app.settings.umo_values(self.pack)
        value_names = _order_flags(
            [k for k, info in live.items()
             if not info.get("switch") and k in UMO_DEFAULT_VALUES],
            UMO_VALUE_ORDER,
            {},
        )
        for i, key in enumerate(value_names):
            help_text = (live.get(key) or {}).get("help") or ""
            col = vbox(spacing=0)
            col.set_hexpand(True)
            col.pack_start(bold("--" + key), False, False, 0)
            if help_text:
                col.pack_start(dim(help_text, wrap=True), False, False, 0)
            vgrid.attach(col, 0, i, 1, 1)
            entry = Gtk.Entry()
            entry.set_text(current.get(key, ""))
            entry.set_width_chars(14)
            entry.set_valign(Gtk.Align.CENTER)
            entry.set_tooltip_text(help_text)
            entry.connect("changed", self._changed)
            self.entries[key] = entry
            vgrid.attach(entry, 1, i, 1, 1)
        self.body.pack_start(vgrid, False, False, 0)
        self._pack_preview()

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
