"""About: the native Gtk.AboutDialog (brief 50), fed from the single constants."""

import subprocess

from gi.repository import GLib, Gtk

from gui.icons import APP_ICON
from momw_integrator import REPO_URL, __version__, sandbox

# General wording; README.md carries the feature-level detail.
DESCRIPTION = (
    "A companion app for Modding-OpenMW mod lists: it builds each pack's "
    "openmw.cfg and keeps your custom mods and rules in sync with the "
    "folders on disk."
)

LOGO_ICON = APP_ICON
# Owner 12-10: the stock logo-icon-name render reads oversized; the GTK demo
# about-dialog scale was the reference, then one step up from it.
LOGO_PIXELS = 64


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


def _enlarge_name(dlg, name):
    """GtkAboutDialog bolds the program name but never sizes it; the owner
    wants it a step larger. The template label is private, so find it by text
    and re-apply the markup with a size span."""
    found = []

    def walk(w):
        if isinstance(w, Gtk.Label) and w.get_text() == name:
            found.append(w)
        if isinstance(w, Gtk.Container):
            w.forall(walk)

    walk(dlg)
    for lb in found:
        lb.set_markup(
            '<span size="larger" weight="bold">%s</span>'
            % GLib.markup_escape_text(name)
        )


def _cap_comments(dlg):
    """Owner 12-16: the self-sized About stretches the description into long
    lines; cap the comments label so the window reads narrower."""
    def walk(w):
        if isinstance(w, Gtk.Label) and w.get_text() == DESCRIPTION:
            w.set_max_width_chars(48)
        if isinstance(w, Gtk.Container):
            w.forall(walk)

    walk(dlg)


def about_dialog(app):
    """The configured native dialog; Gtk.AboutDialog sizes itself."""
    dlg = Gtk.AboutDialog(transient_for=app.win, modal=True)
    dlg.set_program_name(app.win.get_title())
    dlg.set_version("Version: " + __version__)
    dlg.set_comments(DESCRIPTION)
    dlg.set_website(REPO_URL)
    dlg.set_website_label("GitHub repository")
    # Owner 12-16: no copyright line and no license text in About; the
    # LICENSE file in the repository remains the legal source.
    theme = Gtk.IconTheme.get_default()
    if theme is not None and theme.has_icon(LOGO_ICON):
        dlg.set_logo(theme.load_icon(LOGO_ICON, LOGO_PIXELS, Gtk.IconLookupFlags.FORCE_SIZE))
    else:
        dlg.set_logo_icon_name(LOGO_ICON)
    _enlarge_name(dlg, app.win.get_title())
    _cap_comments(dlg)
    return dlg


def show_about(app):
    dlg = about_dialog(app)
    dlg.run()
    dlg.destroy()