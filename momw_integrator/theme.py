"""Theme handling: one selector set for both owner themes.

Structural and semantic colours come from the live GTK theme's named tokens.
The only non-token colours are two owner-approved state constants (INFO_COLOR,
PENDING_COLOR) for hues no theme token provides under either owner theme; they
are the single sanctioned exception and are used by name only. Row tints and
dimming derive from those colours by mixing toward the theme base, never a
forced literal. No branching by theme name or luminance, no per-theme palette,
no silent fallback: a required token that does not resolve raises a named error.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

# Owner decision (brief 40): info_color is undefined under BOTH owner themes and
# no purple token exists, so these two constants are the only non-token colours.
INFO_COLOR = "#3584e4"
PENDING_COLOR = "#8b6fc7"

# Share of the state colour mixed into theme_base_color for a row band. Chosen
# so the state text keeps a WCAG contrast ratio >= 3.0 on its own tint under
# both owner themes (the guardian leg measures this).
ROW_TINT = 0.08

_CSS_ACCENTS = """
.header-menu separator {
    background-color: alpha(@theme_fg_color, 0.28);
    min-height: 1px;
    /* Owner exception (brief 41): the theme's menu-separator margin is the gap
       around the rule; zero it here. Other menu items keep their theme padding. */
    margin: 0;
    padding: 0;
}
/* Locked (checked + insensitive) checkbox on a selected row: the theme keeps a
   light insensitive box whose cross stays below 3.0 contrast on the selection
   band and never follows the inverted fg. Replace it with a bare checkmark
   recoloured by the selected foreground, so the icon inverts like the text
   (brief 41). One selector set for both owner themes; token colour only. */
treeview check:checked:disabled:selected {
    background-image: none;
    background-color: transparent;
    border-color: transparent;
    box-shadow: none;
    -gtk-icon-shadow: none;
    color: @theme_selected_fg_color;
    -gtk-icon-source: -gtk-icontheme("object-select-symbolic");
}
"""

C = {}


def _hex(color):
    return "#%02x%02x%02x" % (
        max(0, min(255, round(color.red * 255))),
        max(0, min(255, round(color.green * 255))),
        max(0, min(255, round(color.blue * 255))),
    )


def _parse(spec):
    out = Gdk.RGBA()
    out.parse(spec)
    return out


def _mix(a, b, t):
    out = Gdk.RGBA()
    out.red = a.red + (b.red - a.red) * t
    out.green = a.green + (b.green - a.green) * t
    out.blue = a.blue + (b.blue - a.blue) * t
    out.alpha = 1.0
    return out


def _token(ctx, name):
    found, color = ctx.lookup_color(name)
    if found and color.alpha > 0.01:
        return color
    return None


def init(widget=None):
    """Resolve the single palette from the live theme's named tokens."""
    ctx = widget.get_style_context() if widget is not None else Gtk.StyleContext()
    names = (
        "theme_bg_color",
        "theme_base_color",
        "theme_fg_color",
        "borders",
        "success_color",
        "warning_color",
        "error_color",
    )
    resolved = {name: _token(ctx, name) for name in names}
    missing = [name for name, color in resolved.items() if color is None]
    if missing:
        raise RuntimeError("theme tokens undefined: %s" % ", ".join(missing))

    bg = resolved["theme_bg_color"]
    base = resolved["theme_base_color"]
    fg = resolved["theme_fg_color"]
    success = resolved["success_color"]
    warning = resolved["warning_color"]
    error = resolved["error_color"]
    info = _parse(INFO_COLOR)
    pending = _parse(PENDING_COLOR)

    def tint(color):
        return _hex(_mix(base, color, ROW_TINT))

    palette = {
        "panel": _hex(base),
        "border": _hex(resolved["borders"]),
        "text": _hex(fg),
        "muted": _hex(_mix(bg, fg, 0.58)),
        "card_hover": _hex(_mix(bg, fg, 0.06)),
        "ok": _hex(success),
        "warn": _hex(warning),
        "bad": _hex(error),
        "info": _hex(info),
        "pending": _hex(pending),
        "row_ok": tint(success),
        "row_warn": tint(warning),
        "row_bad": tint(error),
        "row_info": tint(info),
        "row_pending": tint(pending),
    }
    C.clear()
    C.update(palette)

    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS_ACCENTS.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    assert screen is not None
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
