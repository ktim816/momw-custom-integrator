"""Hairline strike-through cell rendering, shared by the dry-run and the dialogs.

Pango takes the strike thickness from the font metrics with no way to thin it, so
the rule is drawn here instead of through markup.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo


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
    (first line index the italic applies to), `marker` (a pixbuf drawn in the
    reserved slot) and `marker_slot` (the slot width in px, reserved on every
    row so text stays on one vertical).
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
        # Selection and prelight are painted by the TreeView across the whole
        # row; a band here would leave them visible only in the other cells.
        # flags is a Gtk.CellRendererState: SELECTED is bit 0 here, whereas
        # StateFlags.SELECTED (bit 2) is INSENSITIVE in this enum - the old mask
        # never matched a selected row.
        selected = bool(flags & Gtk.CellRendererState.SELECTED)
        state_row = flags & (Gtk.CellRendererState.SELECTED | Gtk.CellRendererState.PRELIT)
        if self.get_property("background-set") and not state_row:
            bg = self.get_property("background-rgba")
            if bg is not None:
                cr.save()
                cr.rectangle(
                    background_area.x,
                    background_area.y,
                    background_area.width,
                    background_area.height,
                )
                cr.set_source_rgba(bg.red, bg.green, bg.blue, bg.alpha)
                cr.fill()
                cr.restore()

        ctx = widget.get_style_context()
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
            cr.save()
            Gdk.cairo_set_source_pixbuf(
                cr,
                self.marker,
                x,
                cell_area.y + (cell_area.height - self.marker.get_height()) / 2,
            )
            cr.paint()
            cr.restore()
        x += self.marker_slot
        avail = max(0, cell_area.width - 2 * xpad - self.marker_slot)

        for index, text in enumerate(self.lines):
            layout = self._layout(widget, text, avail, index)
            _ink, logical = layout.get_pixel_extents()
            height = layout.get_pixel_size()[1]
            line_x = x + max(0, (avail - logical.width) / 2) if self.center else x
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
