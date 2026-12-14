"""Popover chrome: rows, the shared box, list provider and separators.

Split out of gui/widgets.py (brief 01 B); the chrome stays together.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from gui.icons import (
    ICON_PIXELS,
    MENU_GAP,
    _icon_image,
    gtk_settings,
    menu_icon,
)
from gui.widgets import vbox

POPOVER_SEPARATOR_MARGIN = 3  # Mint-X reference breathing room (owner 12-11)

POPOVER_PAD = 6

def popover_row(label, cb=None, args=(), tip=None, sensitive=True, icon=None):
    """The single Gtk.ModelButton creation point (brief 50): a row for a
    hand-composed popover. ModelButton's own icon property never shows beside
    text (update_visibility: iconic || !has_text), so the row carries its own
    icon+label box; gtk-menu-images visibility is a settings notify handler,
    disconnected on destroy."""
    row = Gtk.ModelButton()
    row.set_property("centered", False)
    row.set_sensitive(sensitive)
    if tip:
        row.set_tooltip_text(tip)
    if cb is not None:
        row.connect("clicked", cb, *args)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=MENU_GAP)
    name = icon or menu_icon(label)
    theme = Gtk.IconTheme.get_default()
    if name and theme is not None and theme.has_icon(name):
        image = _icon_image(name, Gtk.IconSize.MENU, ICON_PIXELS)
        image.set_no_show_all(True)
        settings = gtk_settings()
        if settings is None:
            image.show()
        else:
            def sync(*_):
                image.set_visible(bool(settings.get_property("gtk-menu-images")))

            handler = settings.connect("notify::gtk-menu-images", sync)
            row.connect("destroy", lambda *_: settings.disconnect(handler))
            sync()
        box.pack_start(image, False, False, 0)
    box.pack_start(Gtk.Label(label=label, xalign=0.0), True, True, 0)
    # GtkBin.add refuses a second child: drop ModelButton's internal box first.
    inner = row.get_child()
    if inner is not None:
        row.remove(inner)
    row.add(box)
    box.show_all()
    return row


def popover_box():
    """The standard popover content container (burger-menu reference, owner
    12-14): a zero-spacing vbox with the reference border. Pack popover_row()
    and popover_separator() into it so every popover shares the burger's
    padding and row rhythm."""
    box = vbox(spacing=0)
    box.set_border_width(POPOVER_PAD)
    return box


def popover_list_provider():
    """Row height for a popover checkbox list, matched to the burger-menu
    reference (owner 12-14): probe a ModelButton's theme min-height and apply it
    to rows carrying the `folder-row` class. Horizontal padding stays 0 so the
    checkboxes align with the search entry's left edge; the separator row
    carries no class and keeps its own padded margin."""
    probe = Gtk.Popover()
    ref = Gtk.ModelButton(label="reference")
    probe.add(ref)
    min_height = ref.get_style_context().get_property(
        "min-height", Gtk.StateFlags.NORMAL
    )
    provider = Gtk.CssProvider()
    # Zero the theme's left margin on the check indicator node so the square
    # starts at the row's left edge, flush with the search entry (owner 12-14).
    provider.load_from_data(
        (".folder-row { min-height: %dpx; }"
         ".folder-row check { margin-left: 0; }" % min_height).encode()
    )
    return provider


def _separator_probes():
    """Fresh unshown widgets carrying the theme's RAW popover and menu
    separator colours: a standalone Gtk.StyleContext resolves no theme, the
    live separator's own context would include our correction, and a cached
    probe menu keeps stale colours across theme switches (probed)."""
    pop = Gtk.Popover()
    psep = Gtk.Separator()
    pop.add(psep)
    menu = Gtk.Menu()
    msep = Gtk.SeparatorMenuItem()
    menu.append(msep)
    # The menu must outlive the call: dropping it unparents the probe item
    # and its style path loses the menu ancestor (probed).
    return pop, psep, msep, menu


def _separator_rule():
    """Uniform Mint-X reference margin on every theme (owner 12-11), plus a
    colour fix where the theme paints `popover separator` with the popover
    background itself (Mint-L/Mint-Y, light and dark): an invisible line.
    Borrow the theme's own menu separator colour there. Themes drawing a
    visible line - background or borders, as Mint-X does - keep their colour."""
    pop, psep, msep, _menu = _separator_probes()
    state = Gtk.StateFlags.NORMAL
    bg = pop.get_style_context().get_background_color(state)
    ctx = psep.get_style_context()
    invisible = ctx.get_background_color(state).to_string() == bg.to_string()
    if invisible:
        for side in ("top", "bottom"):
            # border-*-color defaults to opaque currentColor even at zero width.
            if ctx.get_property("border-%s-width" % side, state) == 0:
                continue
            border = ctx.get_property("border-%s-color" % side, state)
            if border.alpha > 0 and border.to_string() != bg.to_string():
                invisible = False
    rule = "separator { margin: %dpx 0;" % POPOVER_SEPARATOR_MARGIN
    if invisible:
        color = msep.get_style_context().get_background_color(state)
        rule += " background-color: %s;" % color.to_string()
    return rule + " }"


def popover_separator():
    """The single Gtk.Separator creation point for popover content (owner
    12-11): a per-widget provider applies _separator_rule(), re-decided on
    gtk-theme-name changes so theme switches re-evaluate. Healthy themes
    keep the theme's own line colour; the vertical margin follows the Mint-X
    reference on every theme."""
    sep = Gtk.Separator()
    provider = Gtk.CssProvider()
    sep.get_style_context().add_provider(
        provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    applied = {"rule": ""}

    def sync(*_):
        rule = _separator_rule()
        if rule != applied["rule"]:
            applied["rule"] = rule
            provider.load_from_data(rule.encode("utf-8"))

    settings = gtk_settings()
    if settings is not None:
        # Idle: the screen's theme provider reloads after the notify, and a
        # hidden popover's separator gets no style-updated of its own.
        handler = settings.connect(
            "notify::gtk-theme-name",
            lambda *_: GLib.idle_add(lambda: (sync(), False)[1]),
        )
        sep.connect("destroy", lambda *_: settings.disconnect(handler))
    sync()
    return sep
