"""ModsView pure helpers: colour hex and mtime sort key (brief 01 B)."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk


ON_PAD = 20


def _dim_hex(tree, fg, bg, amount):
    """Blend a row's effective text colour toward its effective background.

    Ordinary rows carry empty colour strings and inherit from the theme, so an
    empty value must be resolved from the widget's style context rather than
    treated as "nothing to dim" - that early return is why Locked rows stayed at
    full contrast.
    """
    ctx = tree.get_style_context()
    a = Gdk.RGBA()
    if not (fg and a.parse(fg)):
        a = ctx.get_color(Gtk.StateFlags.NORMAL)
    b = Gdk.RGBA()
    if not (bg and b.parse(bg)):
        found, base = ctx.lookup_color("theme_base_color")
        if not found:
            found, base = ctx.lookup_color("theme_bg_color")
        b = base if found else ctx.get_background_color(Gtk.StateFlags.NORMAL)
    parts = []
    for x, y in ((a.red, b.red), (a.green, b.green), (a.blue, b.blue)):
        parts.append(max(0, min(255, int(round((x + (y - x) * amount) * 255)))))
    return "#%02x%02x%02x" % tuple(parts)


def _rgba_hex(rgba):
    """Cell renderers parse opaque hex only, so alpha is folded in beforehand."""
    return "#%02x%02x%02x" % (
        max(0, min(255, int(round(rgba.red * 255)))),
        max(0, min(255, int(round(rgba.green * 255)))),
        max(0, min(255, int(round(rgba.blue * 255)))),
    )


def _mtime_key(mtime, name, order):
    """Default Custom-tab order: newest first, ties by name, unknown dates last."""
    return (mtime is None, -(mtime or 0.0), name, order)
