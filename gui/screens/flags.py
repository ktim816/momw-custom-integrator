"""Flag dialogs shown right before running umo or momw-configurator."""

from gi.repository import Gtk

from gui.widgets import bold, button, dim, vbox
from momw_integrator.settings import (
    DEFAULT_FLAGS,
    FLAG_HELP,
    UMO_DEFAULT_FLAGS,
    UMO_DEFAULT_VALUES,
    UMO_FLAG_HELP,
    UMO_VALUE_HELP,
)


def _pin_row(flag, help_text, on):
    """Visible but uneditable row for a flag owned outside the per-pack store."""
    row = Gtk.Grid(row_spacing=8, column_spacing=12)
    col = vbox(spacing=0)
    col.pack_start(bold("--" + flag), False, False, 0)
    col.pack_start(dim(help_text, wrap=True), False, False, 0)
    row.attach(col, 0, 0, 1, 1)
    sw = Gtk.Switch()
    sw.set_active(bool(on))
    sw.set_sensitive(False)
    sw.set_halign(Gtk.Align.END)
    sw.set_valign(Gtk.Align.CENTER)
    sw.set_tooltip_text("Controlled by Settings")
    row.attach(sw, 1, 0, 1, 1)
    return row


class _SwitchDialog(Gtk.Dialog):
    def __init__(self, app, pack, title, hint, run_label="Run"):
        super().__init__(title=title + " - " + pack, transient_for=app.win, modal=True)
        self.app, self.pack = app, pack
        self.set_default_size(470, 540)
        close = self.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_tooltip_text("Keep the flag changes but run nothing")
        run = self.add_button(run_label, Gtk.ResponseType.OK)
        run.get_style_context().add_class("suggested-action")
        run.set_tooltip_text("Run the command below in your own terminal")
        self._updating = False
        self.body = vbox(spacing=10)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        area.pack_start(bold(title), False, False, 0)
        area.pack_start(dim(hint, wrap=True), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_shadow_type(Gtk.ShadowType.NONE)
        sw.set_vexpand(True)
        sw.add(self.body)
        area.pack_start(sw, True, True, 0)
        area.pack_start(
            button(
                "Reset to defaults",
                self._reset,
                tip="Restore the upstream defaults for this pack",
            ),
            False,
            False,
            0,
        )

    def _switch_grid(self, entries, current, on_change, pinned=()):
        """Switch rows, refreshed from the upstream flag catalog.

        The static help dict remains the fallback and fixes the row order: live
        descriptions overwrite it in place, and flags added upstream are appended
        after the familiar ones. Only the cache is read, so opening the dialog is
        instantaneous and offline-safe. Pinned flags are owned elsewhere and
        never enter the editable grid.
        """
        merged = {k: v for k, v in entries.items() if k not in pinned}
        source = None
        if entries is FLAG_HELP:
            source = ("configurator", "config")
        elif entries is UMO_FLAG_HELP:
            source = ("umo", "install")
        elif entries is UMO_VALUE_HELP:
            source = None
        elif "Umo" in type(self).__name__:
            source = ("umo", "install")
        elif "Configurator" in type(self).__name__:
            source = ("configurator", "config")
        if source is not None:
            from momw_integrator import tool_flags

            live = tool_flags.cached(source[0]).get(source[1]) or {}
            # Injected by the command builders themselves, not a user choice.
            hidden = {"no-customizations"} | set(pinned)
            for flag, info in live.items():
                if not info.get("switch") or flag in hidden:
                    continue
                merged[flag] = info.get("help") or merged.get(flag) or ""
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        switches = {}
        for i, (flag, help_text) in enumerate(merged.items()):
            col = vbox(spacing=0)
            col.pack_start(bold("--" + flag), False, False, 0)
            col.pack_start(dim(help_text, wrap=True), False, False, 0)
            grid.attach(col, 0, i, 1, 1)
            sw = Gtk.Switch()
            sw.set_active(bool(current.get(flag)))
            sw.set_halign(Gtk.Align.END)
            sw.set_valign(Gtk.Align.CENTER)
            sw.set_tooltip_text(help_text)
            sw.connect("notify::active", on_change)
            switches[flag] = sw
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
        beta_on = bool(app.settings["use_beta_site"])
        self.body.pack_start(
            _pin_row("beta", UMO_FLAG_HELP["beta"], beta_on), False, False, 0
        )
        if beta_on:
            # beta only applies to synced data, so sync is pinned on with it.
            self.body.pack_start(
                _pin_row("sync", UMO_FLAG_HELP["sync"], True), False, False, 0
            )
        pinned = {"beta", "sync"} if beta_on else {"beta"}
        grid, self.switches = self._switch_grid(
            UMO_FLAG_HELP, app.settings.umo_flags(pack), self._changed, pinned=pinned
        )
        self.body.pack_start(grid, False, False, 0)
        self.body.pack_start(Gtk.Separator(), False, False, 4)
        self.body.pack_start(bold("Value options"), False, False, 0)

        self.entries = {}
        vgrid = Gtk.Grid(row_spacing=8, column_spacing=12)
        current = app.settings.umo_values(pack)
        for i, (key, help_text) in enumerate(UMO_VALUE_HELP.items()):
            col = vbox(spacing=0)
            col.pack_start(bold("--" + key), False, False, 0)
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

        self.body.pack_start(Gtk.Separator(), False, False, 4)
        self.body.pack_start(bold("Resulting command"), False, False, 0)
        self.preview = dim("", wrap=True)
        self.body.pack_start(self.preview, False, False, 0)
        self._preview()
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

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
            entry.set_text(UMO_DEFAULT_VALUES[key])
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
        if baseline:
            pin = Gtk.Grid(row_spacing=8, column_spacing=12)
            col = vbox(spacing=0)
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
                "Always on for Refresh Config; clearing it would turn the "
                "baseline into a full run"
            )
            pin.attach(fixed, 1, 0, 1, 1)
            self.body.pack_start(pin, False, False, 0)
        self.body.pack_start(
            _pin_row(
                "beta",
                "Follows Use beta site in Settings; the run reads pack data "
                "from the chosen site.",
                bool(app.settings["use_beta_site"]),
            ),
            False,
            False,
            0,
        )
        current = (
            app.settings.refresh_flags(pack)
            if self._baseline
            else app.settings.flags(pack)
        )
        grid, self.switches = self._switch_grid(
            FLAG_HELP, current, self._changed, pinned={"beta"}
        )
        self.body.pack_start(grid, False, False, 0)
        self.body.pack_start(Gtk.Separator(), False, False, 4)
        self.body.pack_start(bold("Resulting command"), False, False, 0)
        self.preview = dim("", wrap=True)
        self.body.pack_start(self.preview, False, False, 0)
        self._preview()
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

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
