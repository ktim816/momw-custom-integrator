"""Theme handling: one selector set for both owner themes.

Structural and semantic colours come from the live GTK theme's named tokens.
The only non-token colours are two owner-approved state constants (INFO_COLOR,
PENDING_COLOR) for hues no theme token provides under either owner theme; they
are the single sanctioned exception and are used by name only. Row tints and
dimming derive from those colours by mixing toward the theme base, never a
forced literal. No branching by theme name or luminance, no per-theme palette,
no silent fallback: a required token that does not resolve raises a named error.
"""

import colorsys

import cairo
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

# Hover (brief 42). One shared mix fraction, kept small (5-10%) so the state
# text stays readable: neutral rows mix theme_base_color toward
# theme_selected_bg_color; tinted rows enrich their REST tint with the pure
# state hue. Mixing toward theme_fg_color instead adds grey and reads as a
# dirty purple/red wash (owner feedback), so the hue itself is the mix target.
HOVER_MIX = 0.08

# Selection of tinted rows (brief 42): shade(state hue, k_sel) so white
# (theme_selected_fg_color) text keeps a WCAG contrast >= 4.5 under BOTH owner
# themes. Per-state fractions, fixed constants; the guardian leg measures the
# rendered band. Neutral-row selection is left to the theme. The shade keeps the
# hue and lifts saturation (HSV value=k_sel, sat+SEL_SAT_BOOST): a plain RGB
# multiply turns the orange warn band rust/brown (owner feedback).
SEL_SHADE = {"ok": 0.52, "warn": 0.80, "bad": 0.89, "info": 0.95, "pending": 0.95}
SEL_SAT_BOOST = 0.25

# The gradient owner theme paints its neutral selection as a vertical value
# gradient (measured top->bottom value ratio ~0.77); tinted selections mirror
# that transition in the state hue (HSV value scaled, hue/sat kept so orange
# stays orange). The flat owner theme gets no gradient / frame.
SEL_GRAD_TOP = 1.12
SEL_GRAD_BOT = 0.85
# The gradient theme also frames its neutral selection with darker top/bottom
# lines (measured ~0.8 of the band mid value); tinted selections get the same
# frame in the state hue. Flat themes get no frame.
SEL_BORDER = 0.80

# Alpha tokens (brief 49): current values named, NOT unified. DIM_FG_ALPHA is
# the dim foreground share (pack-card dim labels, disclosure arrows).
DIM_FG_ALPHA = 0.62
FOLD_MARK_ALPHA = 0.7
DISABLED_LABEL_ALPHA = 0.55

_CSS_ACCENTS = """
/* Status line severity (network reporting): state colors resolved at init
   out of the theme tokens - hue kept, value lowered on light backgrounds so
   the line reads there; dark themes keep the token untouched (owner 12-10).
   One selector set, no theme-name branching, default font weight: a fg-tinted
   shadow read dirty, 500/600 weights and a fg-mix (rust/brown) were rejected. */
statusbar.momw-status-warn label {
    color: %s;
}
statusbar.momw-status-error label {
    color: %s;
}
"""

C = {}
_SEL_BY_HUE = {}
_SEL_K_BY_HUE = {}
# Live accent provider and its loaded CSS: the separator gates compare a
# measurement against the same CSS with any separator rule stripped, so they
# need the exact provider handle, not a second copy of the rules.
_provider = None
_css = ""
def _selection_is_gradient(ctx):
    """Measure whether the live theme paints its neutral row selection as a
    vertical gradient or flat: render the treeview selection background and
    compare band top vs bottom. Data-driven, no theme-name branching; tinted
    selections mirror whichever the theme does."""
    ctx.save()
    ctx.set_state(Gtk.StateFlags.SELECTED)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 40, 22)
    cr = cairo.Context(surf)
    Gtk.render_background(ctx, cr, 0, 0, 40, 22)
    surf.flush()
    ctx.restore()
    data = surf.get_data()
    stride = surf.get_stride()

    def px(y):
        o = y * stride + 20 * 4
        return (data[o + 2], data[o + 1], data[o])

    return max(abs(a - b) for a, b in zip(px(2), px(19))) > 6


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


def mix(a, b, t):
    """Mix two Gdk.RGBA colours; t is the share of b. Result is opaque.
    Single owner of colour blending (brief 47): gui imports this."""
    out = Gdk.RGBA()
    out.red = a.red + (b.red - a.red) * t
    out.green = a.green + (b.green - a.green) * t
    out.blue = a.blue + (b.blue - a.blue) * t
    out.alpha = 1.0
    return out


def _shade(color, k):
    """Darken to HSV value=k while keeping the hue and lifting saturation, so a
    deep orange still reads orange (a plain RGB multiply reads rust/brown)."""
    h, s, _v = colorsys.rgb_to_hsv(color.red, color.green, color.blue)
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s + SEL_SAT_BOOST), k)
    out = Gdk.RGBA()
    out.red, out.green, out.blue, out.alpha = r, g, b, 1.0
    return out


def _severity(color, light):
    """State color readable on the bar background: on light themes lower the
    HSV value and lift saturation (a plain RGB multiply or a fg-mix reads
    rust/brown); dark themes keep the token, which already reads there."""
    if not light:
        return color
    h, s, v = colorsys.rgb_to_hsv(color.red, color.green, color.blue)
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s + 0.15), min(v, 0.62))
    out = Gdk.RGBA()
    out.red, out.green, out.blue, out.alpha = r, g, b, 1.0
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
    light = (0.2126 * bg.red + 0.7152 * bg.green + 0.0722 * bg.blue) > 0.5

    def tint(color):
        return _hex(mix(base, color, ROW_TINT))

    # Readable severity TEXT colors: hue kept, value lowered on light
    # backgrounds (the say() status-line mechanism). Every colored severity
    # text output uses these, never the raw warn/bad tokens (contract).
    text_warn = _hex(_severity(warning, light))
    text_bad = _hex(_severity(error, light))

    palette = {
        "panel": _hex(base),
        "border": _hex(resolved["borders"]),
        "text": _hex(fg),
        "muted": _hex(mix(bg, fg, 0.58)),
        "card_hover": _hex(mix(bg, fg, 0.06)),
        "ok": _hex(success),
        "warn": _hex(warning),
        "bad": _hex(error),
        "text_warn": text_warn,
        "text_bad": text_bad,
        "info": _hex(info),
        "pending": _hex(pending),
        "row_ok": tint(success),
        "row_warn": tint(warning),
        "row_bad": tint(error),
        "row_info": tint(info),
        "row_pending": tint(pending),
        "sel_ok": _hex(_shade(success, SEL_SHADE["ok"])),
        "sel_warn": _hex(_shade(warning, SEL_SHADE["warn"])),
        "sel_bad": _hex(_shade(error, SEL_SHADE["bad"])),
        "sel_info": _hex(_shade(info, SEL_SHADE["info"])),
        "sel_pending": _hex(_shade(pending, SEL_SHADE["pending"])),
    }
    C.clear()
    C.update(palette)
    _SEL_BY_HUE.clear()
    _SEL_K_BY_HUE.clear()
    for key in ("ok", "warn", "bad", "info", "pending"):
        _SEL_BY_HUE[C[key]] = C["sel_" + key]
        _SEL_K_BY_HUE[C[key]] = SEL_SHADE[key]

    global _provider, _css
    screen = Gdk.Screen.get_default()
    assert screen is not None
    if _provider is not None:
        Gtk.StyleContext.remove_provider_for_screen(screen, _provider)
    _css = _CSS_ACCENTS % (text_warn, text_bad)
    _provider = Gtk.CssProvider()
    _provider.load_from_data(_css.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        screen, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def selection_band(hue_hex):
    """Selection band for a tinted row: shade(state hue, k_sel). None for a
    neutral hue (its selection stays the theme's). Keyed by the state colour
    hex, so no theme-name branching."""
    return _SEL_BY_HUE.get(hue_hex)


def selection_gradient(hue_hex, ctx):
    """(top, bottom, border) hex of the tinted selection's vertical value
    gradient plus its darker top/bottom frame, mirroring the theme's neutral
    selection in the state hue. None for a neutral hue or a flat theme."""
    if not _selection_is_gradient(ctx):
        return None
    k = _SEL_K_BY_HUE.get(hue_hex)
    if k is None:
        return None
    hue = _parse(hue_hex)
    return (
        _hex(_shade(hue, k * SEL_GRAD_TOP)),
        _hex(_shade(hue, k * SEL_GRAD_BOT)),
        _hex(_shade(hue, k * SEL_BORDER)),
    )


def hover_band(ctx, tint_hex, hue_hex, tinted):
    """Hover band (brief 42). Tinted rows enrich their REST tint with the pure
    state hue by the small HOVER_MIX fraction (clean, no grey wash, text stays
    readable); neutral rows mix theme_base_color toward theme_selected_bg_color.
    Tokens / owner state constants only."""
    if tinted and tint_hex and hue_hex:
        return _hex(mix(_parse(tint_hex), _parse(hue_hex), HOVER_MIX))
    found, base = ctx.lookup_color("theme_base_color")
    found2, sel = ctx.lookup_color("theme_selected_bg_color")
    if found and found2:
        return _hex(mix(base, sel, HOVER_MIX))
    raise RuntimeError("hover tokens undefined: theme_base_color/theme_selected_bg_color")
