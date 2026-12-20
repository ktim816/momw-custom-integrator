"""ModsView pure helpers: colour hex and date sort key (brief 82)."""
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


def _date_key(date, name, order, desc=True):
    """Date order: unknown dates last in both directions, ties by name."""
    return (date is None, -(date or 0.0) if desc else (date or 0.0), name, order)
