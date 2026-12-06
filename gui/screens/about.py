"""About dialog: name, version, description and an Open Repository button."""

import subprocess

from gi.repository import GLib, Gtk

from gui.widgets import button, dim
from momw_integrator import REPO_URL, __version__, sandbox

# Condensed from README.md's opening description (read-only source of wording).
DESCRIPTION = (
    "Customizes Modding-OpenMW mod lists: per-pack openmw.cfg generation, "
    "custom mod enable/disable, and rule adaptation when a pack's folder "
    "layout changes."
)


def open_external(target):
    """xdg-open through the host shim, the same path Flatpak jobs take."""
    try:
        subprocess.Popen(
            sandbox.host_command(["xdg-open", str(target)]),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        return False


class AboutDialog(Gtk.Dialog):
    """Compact card centred on the parent; Open Repository uses open_external."""

    def __init__(self, app):
        super().__init__(
            title="About", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        self.app = app
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        # Width follows the step-3 notice, read from the live widget.
        notice = app.screens["mods"].state.get_child_by_name("notice")
        self.set_size_request(notice.get_size_request()[0], -1)

        open_btn = button(
            "Open Repository", style="suggested-action", icon="web-browser-symbolic"
        )
        open_btn.set_always_show_image(True)
        self.add_action_widget(open_btn, Gtk.ResponseType.ACCEPT)
        close = button("Close", icon="window-close-symbolic")
        close.set_always_show_image(True)
        close.set_can_default(True)
        self.add_action_widget(close, Gtk.ResponseType.CLOSE)
        self.set_default_response(Gtk.ResponseType.CLOSE)
        self.connect("response", self._on_response)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(12)
        name = Gtk.Label(xalign=0.5)
        name.set_markup(
            '<span size="x-large" weight="bold">%s</span>'
            % GLib.markup_escape_text(app.win.get_title())
        )
        area.pack_start(name, False, False, 0)
        version = dim("Version " + __version__)
        version.set_xalign(0.5)
        area.pack_start(version, False, False, 0)
        desc = dim(DESCRIPTION, wrap=True)
        desc.set_max_width_chars(64)
        desc.set_xalign(0.5)
        desc.set_justify(Gtk.Justification.CENTER)
        area.pack_start(desc, False, False, 0)
        self.show_all()

    def _on_response(self, _dlg, response):
        if response == Gtk.ResponseType.ACCEPT and not open_external(REPO_URL):
            self.app.say("Could not open " + REPO_URL)
