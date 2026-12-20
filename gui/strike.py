"""Hairline strike-through cell rendering, shared by the dry-run and the dialogs.

Pango takes the strike thickness from the font metrics with no way to thin it, so
the rule is drawn here instead of through markup.
"""

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo

from momw_integrator import theme

# Marker geometry and pixbufs, shared by the mods table, the rule order dialog
# and the adapt dialog (brief 75 moved them out of rule_migration so startup
# never imports the dialog module). The pixbufs bake on first attribute access,
# not at import: the arrows are read only when a table with fold groups is
# exposed, the glyphs only when the adapt dialog opens.
MARKER_WIDTH = 18
MARKER_HEIGHT = 16


def _surface():
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, MARKER_HEIGHT, MARKER_HEIGHT)


def _finish(surface):
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, MARKER_HEIGHT, MARKER_HEIGHT)


def _theme_color(name, alpha=1.0):
    found, color = Gtk.StyleContext().lookup_color(name)
    if not found:
        raise RuntimeError("theme token undefined: %s" % name)
    return (color.red, color.green, color.blue, alpha)


def _arrow(down):
    surface = _surface()
    cr = cairo.Context(surface)
    cr.set_source_rgba(*_theme_color("theme_fg_color", theme.DIM_FG_ALPHA))
    if down:
        cr.move_to(3, 6)
        cr.line_to(13, 6)
        cr.line_to(8, 12)
    else:
        cr.move_to(6, 3)
        cr.line_to(12, 8)
        cr.line_to(6, 13)
    cr.close_path()
    cr.fill()
    return _finish(surface)


def _glyph_remove():
    surface = _surface()
    cr = cairo.Context(surface)
    cr.set_line_width(1.3)
    cr.set_source_rgba(*_theme_color("error_color"))
    cr.arc(8, 8, 5.2, 0, 6.2832)
    cr.stroke()
    cr.move_to(5.2, 8)
    cr.line_to(10.8, 8)
    cr.stroke()
    return _finish(surface)


def _glyph_rewrite():
    surface = _surface()
    cr = cairo.Context(surface)
    cr.set_line_width(1.3)
    cr.set_source_rgba(*_theme_color("warning_color"))
    cr.move_to(3.5, 8)
    cr.line_to(11, 8)
    cr.stroke()
    cr.move_to(8.2, 5.2)
    cr.line_to(11.4, 8)
    cr.line_to(8.2, 10.8)
    cr.stroke()
    return _finish(surface)


_MARKER_BAKERS = {
    "ARROW_OPEN": lambda: _arrow(True),
    "ARROW_SHUT": lambda: _arrow(False),
    "GLYPH_GONE": _glyph_remove,
    "GLYPH_EDIT": _glyph_rewrite,
}
_MARKERS = {}


def __getattr__(name):
    baker = _MARKER_BAKERS.get(name)
    if baker is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    if name not in _MARKERS:
        _MARKERS[name] = baker()
    return _MARKERS[name]


# Full-coverage alpha masks derived from the baked marker pixbufs, keyed by the
# pixbuf. The arrows are baked dim (alpha < 1) for the resting look; selection
# needs the shape at full opacity so the inverted fg keeps contrast >= 3.0 on
# the selection band. Normalising by the peak alpha keeps this decoupled from
# the baking constant and preserves the antialiased edges.
_FULL_MASKS = {}


def _marker_mask(pixbuf, full):
    surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)
    if not full:
        return surface
    cached = _FULL_MASKS.get(pixbuf)
    if cached is not None:
        return cached
    surface.flush()
    data = surface.get_data()
    peak = max(data[3::4]) if len(data) else 0
    if 0 < peak < 255:
        scale = 255.0 / peak
        for i in range(3, len(data), 4):
            data[i] = min(255, round(data[i] * scale))
        surface.mark_dirty()
    _FULL_MASKS[pixbuf] = surface
    return surface


_GRAD_STOP_TOP = 0.0
_GRAD_STOP_BOT = 1.0


def _parse_rgba(spec):
    out = Gdk.RGBA()
    out.parse(spec)
    return out


def _selection_band(hue_hex, ctx):
    """(band, grad) for a selected row: gradient first, flat band fallback."""
    grad = theme.selection_gradient(hue_hex, ctx)
    if grad is None:
        selhex = theme.selection_band(hue_hex)
        if selhex is not None:
            return _parse_rgba(selhex), None
    return None, grad


def _paint_band(cr, x, y, w, h, band, grad):
    """Fill a row band: a vertical value gradient (selection, mirroring the
    theme's neutral-selection transition) or a flat colour (rest / hover)."""
    if grad is not None:
        top = _parse_rgba(grad[0])
        bot = _parse_rgba(grad[1])
        border = _parse_rgba(grad[2])
        lg = cairo.LinearGradient(x, y, x, y + h)
        lg.add_color_stop_rgba(_GRAD_STOP_TOP, top.red, top.green, top.blue, top.alpha)
        lg.add_color_stop_rgba(_GRAD_STOP_BOT, bot.red, bot.green, bot.blue, bot.alpha)
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.set_source(lg)
        cr.fill()
        cr.set_source_rgba(border.red, border.green, border.blue, border.alpha)
        cr.rectangle(x, y, w, 1)
        cr.rectangle(x, y + h - 1, w, 1)
        cr.fill()
        cr.restore()
    elif band is not None:
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.set_source_rgba(band.red, band.green, band.blue, band.alpha)
        cr.fill()
        cr.restore()


class StrikeCellRenderer(Gtk.CellRendererText):
    """One or two stacked lines, with a hairline through the first.

    Rendering is owned here because Pango takes the strike thickness from the font
    metrics with no way to thin it, and markup cannot express a 1px gap between
    two lines.

    Every size vfunc is overridden and the request mode is CONSTANT_SIZE:
    Gtk.CellRendererText implements height-for-width and GTK prefers that path, so
    an inherited implementation measured the parent's text property and returned a
    single line - the replacement line was then drawn outside the cell and clipped.

    Markup is not interpreted: callers set `lines`, `strike_first`, `bold`,
    `bold_to` (exclusive line index the bold stops at), `italic`, `italic_from`
    (first line index the italic applies to), `center` / `right` (horizontal
    placement of the lines), `marker` (a pixbuf drawn in the reserved slot) and
    `marker_slot` (the slot width in px, reserved on every row so text stays on
    one vertical).
    """

    def __init__(self):
        super().__init__()
        self.lines = []
        self.strike_first = False
        self.bold = False
        self.bold_to = None
        self.italic = False
        self.italic_from = 0
        self.center = False
        self.right = False
        self.marker = None
        self.marker_slot = 0
        self.line_gap = 4
        self.ellipsize = Pango.EllipsizeMode.MIDDLE
        self.set_property("yalign", 0.0)

    def _layout(self, widget, text, width, index=0):
        layout = widget.create_pango_layout(text)
        layout.set_ellipsize(self.ellipsize)
        italic = self.italic and index >= self.italic_from
        bold = self.bold and (self.bold_to is None or index < self.bold_to)
        if bold or italic:
            desc = widget.get_style_context().get_font(Gtk.StateFlags.NORMAL)
            desc = desc.copy() if desc is not None else Pango.FontDescription()
            if bold:
                desc.set_weight(Pango.Weight.BOLD)
            if italic:
                desc.set_style(Pango.Style.ITALIC)
            layout.set_font_description(desc)
        if width > 0:
            layout.set_width(width * Pango.SCALE)
        return layout

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_get_preferred_width(self, widget):
        xpad = self.get_property("xpad") or 0
        widest = 0
        for index, text in enumerate(self.lines):
            widest = max(
                widest, self._layout(widget, text, -1, index).get_pixel_size()[0]
            )
        return (0, widest + self.marker_slot + 2 * xpad)

    def do_get_preferred_height(self, widget):
        ypad = self.get_property("ypad") or 0
        total = 0
        for index, text in enumerate(self.lines):
            total += self._layout(widget, text, -1, index).get_pixel_size()[1]
        if len(self.lines) > 1:
            total += self.line_gap * (len(self.lines) - 1)
        return (total + 2 * ypad, total + 2 * ypad)

    def do_get_preferred_height_for_width(self, widget, width):
        return self.do_get_preferred_height(widget)

    def do_get_preferred_width_for_height(self, widget, height):
        return self.do_get_preferred_width(widget)

    def do_render(self, cr, widget, background_area, cell_area, flags):
        # State-aware row band (brief 42). flags is a Gtk.CellRendererState:
        # SELECTED is bit 0 here, whereas StateFlags.SELECTED (bit 2) is
        # INSENSITIVE in this enum - the old mask never matched a selected row.
        # Rest: the semantic tint. Hover (PRELIT): a small state-dependent shift
        # of the rest tint toward fg (tinted) or base toward selected_bg
        # (neutral), so the state text never blends into the band. Selection:
        # tinted rows paint shade(hue, k_sel) so white text keeps contrast
        # >= 4.5; neutral rows yield to the theme's selection band.
        selected = bool(flags & Gtk.CellRendererState.SELECTED)
        prelit = bool(flags & Gtk.CellRendererState.PRELIT)
        tinted = self.get_property("background-set")
        ctx = widget.get_style_context()
        hue_hex = None
        if self.get_property("foreground-set"):
            frgba = self.get_property("foreground-rgba")
            if frgba is not None:
                hue_hex = theme._hex(frgba)
        tint_hex = None
        if tinted:
            brgba = self.get_property("background-rgba")
            if brgba is not None:
                tint_hex = theme._hex(brgba)
        band = None
        grad = None
        if selected:
            if tinted:
                band, grad = _selection_band(hue_hex, ctx)
        elif prelit:
            band = _parse_rgba(theme.hover_band(ctx, tint_hex, hue_hex, tinted))
        elif tinted:
            band = self.get_property("background-rgba")
        _paint_band(
            cr,
            background_area.x,
            background_area.y,
            background_area.width,
            background_area.height,
            band,
            grad,
        )
        if selected:
            # Invert like the stock text renderer: the theme's selected
            # foreground, not the per-row semantic colour, which stays dark
            # on the dark selection band of a light theme.
            found, fg = ctx.lookup_color("theme_selected_fg_color")
            if not found:
                fg = ctx.get_color(Gtk.StateFlags.SELECTED)
        else:
            fg = self.get_property("foreground-rgba")
            if fg is None or not self.get_property("foreground-set"):
                fg = ctx.get_color(Gtk.StateFlags.NORMAL)
        xpad = self.get_property("xpad") or 0
        ypad = self.get_property("ypad") or 0
        x = cell_area.x + xpad
        y = cell_area.y + ypad
        if self.marker is not None and self.marker_slot:
            # Tint the arrow's alpha mask with the live text colour so the
            # selection inversion reaches it; a baked pixbuf cannot follow the
            # selected fg (brief 41). Rest keeps the theme fg and the
            # baked dim; selection uses the full-coverage mask at full opacity.
            marker_fg = fg if selected else ctx.get_color(Gtk.StateFlags.NORMAL)
            cr.save()
            cr.set_source_rgba(
                marker_fg.red, marker_fg.green, marker_fg.blue, marker_fg.alpha
            )
            cr.mask_surface(
                _marker_mask(self.marker, selected),
                x,
                cell_area.y + (cell_area.height - self.marker.get_height()) / 2,
            )
            cr.restore()
        x += self.marker_slot
        avail = max(0, cell_area.width - 2 * xpad - self.marker_slot)

        for index, text in enumerate(self.lines):
            layout = self._layout(widget, text, avail, index)
            _ink, logical = layout.get_pixel_extents()
            height = layout.get_pixel_size()[1]
            if self.right:
                line_x = x + max(0, avail - logical.width)
            elif self.center:
                line_x = x + max(0, (avail - logical.width) / 2)
            else:
                line_x = x
            cr.save()
            cr.move_to(line_x, y)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, fg.alpha)
            PangoCairo.show_layout(cr, layout)
            cr.restore()
            if index == 0 and self.strike_first and logical.width > 0:
                # Snapped to a half pixel so cairo keeps the rule one pixel wide.
                rule_y = round(y + logical.y + logical.height * 0.55) + 0.5
                cr.save()
                cr.set_line_width(1.0)
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.9)
                cr.move_to(x + logical.x, rule_y)
                cr.line_to(x + logical.x + min(logical.width, avail), rule_y)
                cr.stroke()
                cr.restore()
            y += height
            if index < len(self.lines) - 1:
                y += self.line_gap


class StateToggle(Gtk.CellRendererToggle):
    """Checkbox that looks the SAME in rest, hover and selection (brief 42, owner
    feedback): the theme's rest rendering, where the Locked cross is visible.
    SELECTED and PRELIT are stripped from the check node's render flags so the
    theme never switches to its insensitive-selected variant (whose cross
    vanishes against the selection band) nor to a hover gradient. Only the On
    column's row background is state-aware, painted over the FULL background area
    so it tiles solidly with the name/state columns (no seam).
    """

    def __init__(self):
        super().__init__()
        self.row_hue = None

    def do_render(self, cr, widget, bg_area, cell_area, flags):
        selected = bool(flags & Gtk.CellRendererState.SELECTED)
        prelit = bool(flags & Gtk.CellRendererState.PRELIT)
        ctx = widget.get_style_context()
        tinted = self.get_property("cell-background-set")
        hue_hex = self.row_hue or None
        tint_hex = None
        if tinted:
            brgba = self.get_property("cell-background-rgba")
            if brgba is not None:
                tint_hex = theme._hex(brgba)
        band = None
        grad = None
        if selected:
            if tinted and hue_hex:
                band, grad = _selection_band(hue_hex, ctx)
        elif prelit:
            band = _parse_rgba(theme.hover_band(ctx, tint_hex, hue_hex, tinted))
        _paint_band(cr, bg_area.x, bg_area.y, bg_area.width, bg_area.height, band, grad)
        check_flags = Gtk.CellRendererState(
            flags & ~(Gtk.CellRendererState.PRELIT | Gtk.CellRendererState.SELECTED)
        )
        Gtk.CellRendererToggle.do_render(self, cr, widget, bg_area, cell_area, check_flags)
