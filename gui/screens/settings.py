"""Global preferences: one switch chooses the site for the catalog and tools."""

from gi.repository import Gtk

from gui.widgets import DIALOG_PAD, DIALOG_SPACING, bold, button, dim, vbox
from momw_integrator import momw_api


class SettingsDialog(Gtk.Dialog):
    """Use beta site applies on toggle; opening and Close write nothing."""

    def __init__(self, app):
        super().__init__(
            title="List Source", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        self.app = app
        self.set_default_size(420, 260)
        self.set_resizable(False)
        self.set_size_request(420, 260)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        close = button(
            "Close",
            tip="Close List Source; a flipped switch is already applied",
            icon="window-close-symbolic",
        )
        close.set_always_show_image(True)
        close.set_can_default(True)
        self.add_action_widget(close, Gtk.ResponseType.CLOSE)

        area = self.get_content_area()
        area.set_spacing(DIALOG_SPACING)
        area.set_border_width(DIALOG_PAD)
        row = Gtk.Grid(row_spacing=8, column_spacing=12)
        col = vbox(spacing=0)
        col.pack_start(bold("Use beta site"), False, False, 0)
        body = dim(
            "Fetch the pack catalog from %s and run umo and "
            "momw-configurator with --beta. umo sync is forced on while "
            "beta is in use. Applies immediately, no restart." % momw_api.BETA,
            wrap=True,
        )
        body.set_max_width_chars(46)
        col.pack_start(body, False, False, 0)
        row.attach(col, 0, 0, 1, 1)
        self.switch = Gtk.Switch()
        self.switch.set_active(bool(app.settings["use_beta_site"]))
        self.switch.set_halign(Gtk.Align.END)
        self.switch.set_valign(Gtk.Align.CENTER)
        # Connect after set_active so reflecting the stored value on open
        # never writes it back.
        self.switch.connect("notify::active", self._toggled)
        row.attach(self.switch, 1, 0, 1, 1)
        area.pack_start(row, False, False, 0)
        area.pack_start(Gtk.Box(), True, True, 0)
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()
        self.set_default_response(Gtk.ResponseType.CLOSE)

    def _toggled(self, sw, _param):
        self.app.settings["use_beta_site"] = sw.get_active()
        self.app.settings.save()
        self.app.apply_site_switch()