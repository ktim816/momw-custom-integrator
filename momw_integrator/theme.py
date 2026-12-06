"""Theme handling.

Structural colours come from the live GTK/Cinnamon theme. State hues use the
familiar saturated set the tables were built around, with a dark and a light
variant. Dimming uses opacity, never a forced colour, so a label inside a
selected card keeps the selected foreground.

Path tables opt into GTK's own tree connector lines through the `tree-lined`
style class: the vertical run from a parent's expander down to its children and
the horizontal stub into each child. Plugin tables never carry the class, so
they stay flat.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

SEMANTIC_DARK = {
    "ok": "#4ec9b0",
    "warn": "#d7ba7d",
    "bad": "#f48771",
    "info": "#569cd6",
    "pending": "#c586c0",
    "custom": "#c586c0",
    "row_bad": "#4a2422",
    "row_warn": "#4a3a22",
    "row_off": "#3a2a2a",
    "row_info": "#1e2c3c",
    "row_pending": "#3a2a3d",
}
SEMANTIC_LIGHT = {
    "ok": "#0f7b6c",
    "warn": "#8a6d1f",
    "bad": "#c42b1c",
    "info": "#0f5b9e",
    "pending": "#8b3a86",
    "custom": "#8b3a86",
    "row_bad": "#fbe4e2",
    "row_warn": "#fdf0d5",
    "row_off": "#f3d9d7",
    "row_info": "#e3eefb",
    "row_pending": "#f6e6f5",
}

FALLBACK_DARK = {
    "bg": "#1e1e1e",
    "panel": "#252526",
    "border": "#3c3c3c",
    "text": "#d4d4d4",
    "muted": "#8a8a8a",
    "accent": "#0e639c",
    "accent_hover": "#1177bb",
    "sel": "#094771",
    "card_hover": "#2a2d2e",
}
FALLBACK_LIGHT = {
    "bg": "#fafafa",
    "panel": "#ffffff",
    "border": "#d0d0d0",
    "text": "#1e1e1e",
    "muted": "#6a6a6a",
    "accent": "#0e639c",
    "accent_hover": "#1177bb",
    "sel": "#cce4f7",
    "card_hover": "#efefef",
}
DARK = dict(FALLBACK_DARK, **SEMANTIC_DARK)
LIGHT = dict(FALLBACK_LIGHT, **SEMANTIC_LIGHT)

C = dict(DARK)

_CSS_ACCENTS = """
.dim-label {{ opacity: 0.62; }}
.monospace {{ font-family: monospace; }}
.header-menu separator {{ background-color: alpha(@theme_fg_color, 0.28); min-height: 1px; }}
"""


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


def _named(ctx, names):
    for name in names:
        found, color = ctx.lookup_color(name)
        if found and color.alpha > 0.01:
            return color
    return None


def _usable(color):
    return color is not None and color.alpha > 0.01


def _luminance(color):
    return 0.2126 * color.red + 0.7152 * color.green + 0.0722 * color.blue


def is_dark(widget=None):
    try:
        ctx = widget.get_style_context() if widget is not None else Gtk.StyleContext()
        bg = _named(ctx, ("theme_bg_color", "theme_base_color"))
        if not _usable(bg):
            bg = ctx.get_background_color(Gtk.StateFlags.NORMAL)
        if not _usable(bg):
            return True
        return _luminance(bg) < 0.5
    except Exception:
        return True


def init(widget=None):
    """Resolve structure from the theme, then lay the state palette on top."""
    dark = is_dark(widget)
    fallback = FALLBACK_DARK if dark else FALLBACK_LIGHT
    semantic = SEMANTIC_DARK if dark else SEMANTIC_LIGHT
    ctx = widget.get_style_context() if widget is not None else Gtk.StyleContext()

    bg = _named(ctx, ("theme_bg_color",))
    if not _usable(bg):
        bg = ctx.get_background_color(Gtk.StateFlags.NORMAL)
    base = _named(ctx, ("theme_base_color",))
    fg = _named(ctx, ("theme_fg_color", "theme_text_color"))
    if not _usable(fg):
        fg = ctx.get_color(Gtk.StateFlags.NORMAL)

    if not _usable(bg) or not _usable(fg):
        palette = dict(fallback)
    else:
        if not _usable(base):
            base = bg
        sel = _named(ctx, ("theme_selected_bg_color",)) or _mix(bg, fg, 0.25)
        border = _named(ctx, ("borders", "border_color")) or _mix(bg, fg, 0.22)
        palette = {
            "bg": _hex(bg),
            "panel": _hex(base),
            "border": _hex(border),
            "text": _hex(fg),
            "muted": _hex(_mix(bg, fg, 0.58)),
            "accent": _hex(sel),
            "accent_hover": _hex(_mix(sel, fg, 0.14)),
            "sel": _hex(sel),
            "card_hover": _hex(_mix(bg, fg, 0.06)),
        }

    palette.update(semantic)
    C.clear()
    C.update(palette)

    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS_ACCENTS.format(**C).encode("utf-8"))
    screen = Gdk.Screen.get_default()
    assert screen is not None
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", dark)
    return dark
