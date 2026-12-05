"""MergeDialog preview and the drop-cell renderer, split out of mods.py."""

import math

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk

from gui.icons import decorate_dialog
from gui.strike import StrikeCellRenderer
from gui.widgets import (
    bold,
    button,
    dim,
    hbox,
    scrolled,
    short_path,
    vbox,
)
from momw_integrator.theme import C

def _color(spec):
    rgba = Gdk.RGBA()
    rgba.parse(spec)
    return rgba


def _blend(a, b, t):
    out = Gdk.RGBA()
    out.red = a.red + (b.red - a.red) * t
    out.green = a.green + (b.green - a.green) * t
    out.blue = a.blue + (b.blue - a.blue) * t
    out.alpha = 1.0
    return out


def _rounded_rect(cr, x, y, w, h, r):
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


class DropCellRenderer(Gtk.CellRenderer):
    """A neutral square chip carrying a cross, with its own hover fill.

    Row height is never dictated here: the preferred height is taken from a plain
    text cell, so every table keeps identical rows. The square is fitted into
    whatever height the row already has.

    Padding is tuned in one place:
      PAD_X / PAD_Y  gap between the chip and the cell edges
      GLYPH_PAD      fraction of the side kept clear around the cross;
                     raising it grows the padding without touching row height
      MAX_SIDE       ceiling so the chip stays a tidy square
    """

    PAD_X = 4
    PAD_Y = 2
    GLYPH_PAD = 0.34
    MAX_SIDE = 18
    MIN_SIDE = 10

    def __init__(self, on_drop=None):
        super().__init__()
        self.on_drop = on_drop
        self.hover_path = None
        self._text_probe = Gtk.CellRendererText()
        self.set_property("mode", Gtk.CellRendererMode.ACTIVATABLE)
        self.set_property("xalign", 0.5)
        self.set_property("yalign", 0.5)

    def do_get_preferred_width(self, widget):
        # One source of truth: the chip plus its side padding, so the column
        # can be sized from the same numbers instead of a magic constant.
        side = self.MAX_SIDE + 2 * self.PAD_X
        return (side, side)

    def do_get_preferred_height(self, widget):
        # Defer to a text cell so this column cannot inflate the row.
        try:
            minimum, natural = self._text_probe.get_preferred_height(widget)
        except (TypeError, ValueError):
            minimum, natural = 0, 0
        if natural <= 0:
            minimum, natural = 0, 20
        return (minimum, natural)

    def do_activate(self, event, widget, path, background_area, cell_area, flags):
        if self.on_drop is not None:
            self.on_drop(path)
        return True

    def do_render(self, cr, widget, background_area, cell_area, flags):
        # Square side driven by the tighter axis, then centred in the cell.
        side = min(
            cell_area.width - 2 * self.PAD_X,
            cell_area.height - 2 * self.PAD_Y,
            self.MAX_SIDE,
        )
        if side < self.MIN_SIDE:
            return
        x = cell_area.x + (cell_area.width - side) / 2.0
        y = cell_area.y + (cell_area.height - side) / 2.0

        hovered = False
        if self.hover_path:
            probe = widget.get_path_at_pos(
                int(cell_area.x + cell_area.width / 2),
                int(cell_area.y + cell_area.height / 2),
            )
            hovered = bool(probe and probe[0].to_string() == self.hover_path)
        focused = bool(flags & Gtk.CellRendererState.FOCUSED)

        surface = _color(C["panel"])
        ink = _color(C["text"])
        fill = _blend(surface, ink, 0.16 if hovered else 0.06)
        edge = _blend(surface, ink, 0.40 if hovered else 0.22)
        glyph = _blend(surface, ink, 0.95 if hovered else 0.68)

        radius = max(3.0, side * 0.22)
        _rounded_rect(cr, x + 0.5, y + 0.5, side - 1, side - 1, radius)
        cr.set_source_rgba(fill.red, fill.green, fill.blue, 1.0)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(edge.red, edge.green, edge.blue, 1.0)
        cr.stroke()

        if focused:
            _rounded_rect(
                cr, x + 2.5, y + 2.5, side - 5, side - 5, max(2.0, radius - 2)
            )
            cr.set_line_width(1.0)
            cr.set_source_rgba(glyph.red, glyph.green, glyph.blue, 0.55)
            cr.stroke()

        # The cross occupies what is left after the glyph padding is reserved.
        arm = max(1.5, (side - 2 * side * self.GLYPH_PAD) / 2.0)
        cx = x + side / 2.0
        cy = y + side / 2.0
        cr.set_line_width(1.3)
        cr.set_line_cap(1)  # cairo.LINE_CAP_ROUND
        cr.set_source_rgba(glyph.red, glyph.green, glyph.blue, 1.0)
        cr.move_to(cx - arm, cy - arm)
        cr.line_to(cx + arm, cy + arm)
        cr.move_to(cx + arm, cy - arm)
        cr.line_to(cx - arm, cy + arm)
        cr.stroke()


def _row_tint(widget, accent, amount=0.16):
    """Subtle band from an accent, for palettes without a matching row tone."""
    a = Gdk.RGBA()
    if not accent or not a.parse(accent):
        return None
    ctx = widget.get_style_context()
    found, b = ctx.lookup_color("theme_base_color")
    if not found:
        found, b = ctx.lookup_color("theme_bg_color")
    if not found:
        return None
    parts = [
        max(0, min(255, int(round((x + (y - x) * amount) * 255))))
        for x, y in ((b.red, a.red), (b.green, a.green), (b.blue, a.blue))
    ]
    return "#%02x%02x%02x" % tuple(parts)


def _entry_lines(_column, cell, model, it, _data):
    """Feed the renderer plain lines; the tag decides on the strike."""
    raw = model.get_value(it, 2) or ""
    cell.lines = raw.split("\n")
    cell.strike_first = model.get_value(it, 1) == "REPLACED"
    # Keep the inherited text property in step for anything that reads it.
    cell.set_property("text", raw)


class RebuildPromptDialog(Gtk.Dialog):
    """After a successful Apply, offer to run Rebuild Config now or postpone."""

    def __init__(self, app, pack):
        super().__init__(
            title="Rebuild Config?", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        self.set_default_size(420, 260)
        self.set_resizable(False)
        # resizable=False sizes to the content's NATURAL request, ignoring the
        # default; cap the body's natural width and pin the size so it is 420x260.
        self.set_size_request(420, 260)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        later = button(
            "Later",
            tip="Postpone the rebuild; run Rebuild Config on step 3 later",
            icon="window-close-symbolic",
        )
        run = button(
            "Rebuild Config",
            tip="Run the same Rebuild Config as the step 3 button",
            style="suggested-action",
            icon="preferences-system-symbolic",
        )
        # decorate() leaves icon visibility to gtk-button-images; this prompt
        # carries its meaning in the icons, so show them regardless of that option.
        later.set_always_show_image(True)
        run.set_always_show_image(True)
        later.set_can_default(True)
        run.set_can_default(True)
        self.add_action_widget(later, Gtk.ResponseType.CANCEL)
        self.add_action_widget(run, Gtk.ResponseType.OK)
        # Engine veto (brief 24): the post-Apply prompt is a configurator run too.
        if app.openmw_gate() in ("block", "pending"):
            run.set_sensitive(False)
            run.set_tooltip_text("The beta site requires a newer OpenMW - see step 2.")

        area = self.get_content_area()
        # Tight padding keeps the content min-height under the 260 px default;
        # a taller default would be clamped up to the wrapped body's minimum.
        area.set_spacing(4)
        area.set_border_width(8)
        body = dim(
            "Apply rewrote momw-customizations.toml, but openmw.cfg still "
            "describes the previous order. Rebuild Config runs "
            "momw-configurator without --no-customizations to regenerate "
            "openmw.cfg and the merged plugin for %s. The run can take "
            "several minutes. Later postpones the rebuild; run Rebuild Config "
            "on step 3 when ready." % pack,
            wrap=True,
        )
        body.set_max_width_chars(46)
        area.pack_start(body, False, False, 0)
        # Empty filler gives the box its height; a small fixed gap (not border
        # padding) separates the description from the button row.
        area.pack_start(Gtk.Box(), True, True, 0)
        gap = Gtk.Box()
        gap.set_size_request(-1, 8)
        area.pack_start(gap, False, False, 0)
        decorate_dialog(self)
        # add_action_widget and the content row are not shown by run(); without
        # show_all the modal opens as an empty title bar (buttons and body hidden).
        self.show_all()
        # Escape and the window close button both mean postpone.
        self.set_default_response(Gtk.ResponseType.CANCEL)


class UmoRemoveDialog(Gtk.Dialog):
    """Confirm removing whole custom/umo mods through umo (briefs 24/25).

    Same fixed footprint as RebuildPromptDialog. Every target is listed,
    never "and N more"; the body scrolls so a long list cannot inflate the
    window. Cancel is the default response, so Escape or a stray Enter
    never deletes anything. All text is built once at open and never
    changes while the window lives; the description states the deletion
    conditionally ("When on, ..."), so an armed switch never reads as a
    promise about the current toggle state.
    """

    def __init__(self, app, targets):
        super().__init__(
            title="Remove with umo?", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        self.set_default_size(420, 260)
        self.set_resizable(False)
        self.set_size_request(420, 260)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        cancel = button(
            "Cancel",
            tip="Keep the mods; nothing is deleted",
            icon="window-close-symbolic",
        )
        remove = button(
            "Remove",
            tip="Run umo remove for every listed mod",
            style="destructive-action",
            icon="edit-delete-symbolic",
        )
        cancel.set_always_show_image(True)
        remove.set_always_show_image(True)
        cancel.set_can_default(True)
        remove.set_can_default(True)
        self.add_action_widget(cancel, Gtk.ResponseType.CANCEL)
        self.add_action_widget(remove, Gtk.ResponseType.OK)
        self._app = app
        self.delete_check = Gtk.Switch()
        # UI preference, not consent: absent key means OFF, so an existing
        # install never gets an armed destructive default. Consent is Remove.
        self.delete_check.set_active(
            bool(app.settings["umo_remove_delete_from_disk"])
        )
        self.delete_check.set_halign(Gtk.Align.END)
        self.delete_check.set_valign(Gtk.Align.CENTER)
        self.delete_check.set_tooltip_text(
            "Moves the mod folder and its downloaded archive to the trash"
        )
        self.delete_check.connect("notify::active", self._save_preference)

        area = self.get_content_area()
        area.set_spacing(4)
        area.set_border_width(8)
        self._targets = targets
        self._cache_dir = app.settings["momw_cache_dir"]
        body = dim("", wrap=True)
        body.set_max_width_chars(46)
        # The expanding scroll area stretches the label; its default yalign 0.5
        # would centre the text 43 px below the declared content border. Pin it
        # to the top like the Rebuild prompt; slack stays above the buttons.
        body.set_valign(Gtk.Align.START)
        self._body = body
        area.pack_start(scrolled(body), True, True, 0)
        # Owner layout: a flag-style row (bold head, dim description, toggle
        # at the right) one level above the button row, like the flags dialog.
        col = vbox(spacing=0)
        col.pack_start(bold("Move to trash"), False, False, 0)
        self.delete_desc = dim("", wrap=True)
        # resizable=False sizes to the NATURAL request: cap the description's
        # natural width so the row cannot push the fixed 420 px window wider.
        self.delete_desc.set_max_width_chars(40)
        col.pack_start(self.delete_desc, False, False, 0)
        self.delete_row = hbox(spacing=12)
        self.delete_row.pack_start(col, True, True, 0)
        self.delete_row.pack_start(self.delete_check, False, False, 0)
        area.pack_start(self.delete_row, False, False, 0)
        gap = Gtk.Box()
        gap.set_size_request(-1, 8)
        area.pack_start(gap, False, False, 0)
        self._build_text()
        decorate_dialog(self)
        self.show_all()
        self.set_default_response(Gtk.ResponseType.CANCEL)

    def _save_preference(self, *_):
        """Persist the toggle immediately, even if Cancel follows."""
        self._app.settings["umo_remove_delete_from_disk"] = (
            self.delete_check.get_active()
        )
        self._app.settings.save()

    def _build_text(self):
        """One-shot text: nothing here reacts to the toggle afterwards."""
        desc = (
            "When on, the mod folder and its downloaded archive are moved "
            "to the trash after umo removes the mod from the custom "
            "modlist; they stay recoverable until the trash is emptied."
        )
        if not self._cache_dir:
            desc += (
                "\nMOMW Cache is not set - the cached archive will not be "
                "deleted."
            )
        self.delete_desc.set_text(desc)
        names = "\n".join(name for name, _path in self._targets)
        self._body.set_text(
            "umo will remove the mod(s) below from the custom modlist.\n"
            "%s\n"
            "openmw.cfg and momw-customizations.toml are not changed; until "
            "Rebuild Config runs, the config still references the removed "
            "folders." % names
        )


class NoCustomModsDialog(Gtk.Dialog):
    """Empty custom state: offer the umo update, or report an Update result.

    kind/detail name the condition (brief 14): "empty" (scanned, no mods),
    "missing" (detail = absent root paths), "error" (detail = failure lines).
    offer=False is the report after an explicit Update: Close only, so the
    offer's own OK can never loop back into the same offer.
    """

    TITLES = {
        "empty": "No custom mods found",
        "missing": "Custom folders not found",
        "error": "Custom scan failed",
    }

    def __init__(self, app, kind="empty", detail=(), offer=True):
        super().__init__(
            title=self.TITLES[kind], transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        # Same fixed footprint as RebuildPromptDialog (brief 11 contract).
        self.set_default_size(420, 260)
        self.set_resizable(False)
        self.set_size_request(420, 260)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        close = button(
            "Close",
            tip=(
                "Leave the Custom tabs empty; Update custom mods stays available"
                if offer
                else "Close this report; Update custom mods stays in the header "
                "menu and step 2"
            ),
            icon="window-close-symbolic",
        )
        close.set_always_show_image(True)
        close.set_can_default(True)
        self.add_action_widget(close, Gtk.ResponseType.CANCEL)
        if offer:
            update = button(
                "Update custom mods",
                tip="Run umo install for the custom list, then scan again",
                style="suggested-action",
                icon="view-refresh-symbolic",
            )
            update.set_always_show_image(True)
            update.set_can_default(True)
            self.add_action_widget(update, Gtk.ResponseType.OK)

        area = self.get_content_area()
        area.set_spacing(4)
        area.set_border_width(8)
        body = dim(self._body(kind, detail, offer), wrap=True)
        body.set_max_width_chars(46)
        area.pack_start(body, False, False, 0)
        area.pack_start(Gtk.Box(), True, True, 0)
        gap = Gtk.Box()
        gap.set_size_request(-1, 8)
        area.pack_start(gap, False, False, 0)
        decorate_dialog(self)
        self.show_all()
        self.set_default_response(Gtk.ResponseType.CANCEL)

    @staticmethod
    def _body(kind, detail, offer):
        lines = "\n".join(detail)
        if kind == "missing":
            if offer:
                return (
                    "The custom mod folders were not found:\n" + lines + "\n"
                    "Update custom mods runs umo install for the custom list, "
                    "which creates these folders. Close leaves the tabs empty; "
                    "you can update later from the header menu or step 2."
                )
            return (
                "Update custom mods finished, but the custom mod folders were "
                "not found:\n" + lines + "\numo install creates these folders; "
                "check the terminal output for why they are missing."
            )
        if kind == "error":
            if offer:
                return (
                    "The custom mod scan did not complete:\n" + lines + "\n"
                    "Update custom mods runs umo install for the custom list "
                    "and scans again. Close leaves the tabs as they are."
                )
            return (
                "Update custom mods finished, but the custom mod scan did not "
                "complete:\n" + lines
            )
        if offer:
            return (
                "The custom mod folders were scanned and no mods were found, so "
                "Custom Plugins and Custom Paths are empty. Update custom mods "
                "runs umo install for the custom list and scans again. Close "
                "leaves the tabs empty; you can update later from the header "
                "menu or step 2."
            )
        return (
            "Update custom mods finished and the folders were scanned again: "
            "no mods were found, so Custom Plugins and Custom Paths are empty. "
            "You can update again later from the header menu or step 2."
        )


class MergeDialog(Gtk.Dialog):
    """Dry-run result: merged order with colour-coded inserts."""

    def __init__(self, app, result):
        super().__init__(
            title="Sort result (dry-run)", transient_for=app.win, modal=True
        )
        self.app, self.result = app, result
        self.set_default_size(820, 600)
        close = self.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_tooltip_text("Leave the file untouched - this was a dry run")
        apply_btn = self.add_button("Apply changes", Gtk.ResponseType.OK)
        apply_btn.get_style_context().add_class("suggested-action")
        apply_btn.set_tooltip_text(
            "Write the insert blocks to momw-customizations.toml, keeping a .bak copy first"
        )

        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(14)
        s = result.stats
        area.pack_start(
            dim(
                "Path blocks: %d - plugin blocks: %d - unresolved: %d. Only the insert "
                "section is replaced; removeData, removeContent, replace and append are "
                "preserved. A .bak copy is written first."
                % (s["data_blocks"], s["plugin_blocks"], s["unresolved"]),
                wrap=True,
            ),
            False,
            False,
            0,
        )
        stuck = s.get("nearend_base") or []
        if stuck:
            area.pack_start(
                dim(
                    "%d [NearEnd] entry(ies) are base paths: they are removed from "
                    "their base position and re-inserted at the tail, tagged MOVED."
                    % len(stuck),
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        summary_note = dim("", wrap=True)
        summary_note.set_no_show_all(True)
        area.pack_start(summary_note, False, False, 0)

        nb = Gtk.Notebook()
        replaces = app.replace_map
        cl = app.custom_lists
        off_d = {p for p in cl.all(True) if not cl.enabled(True, p)}
        off_p = {p for p in cl.all(False) if not cl.enabled(False, p)}

        # A base entry switched off by removeData/removeContent is not in the
        # tracked custom lists, so the TOML is read here as the second source.
        from momw_integrator.disabled import read_removed

        removed = read_removed(app.settings["customizations"], app.current_list())
        # A relocated [NearEnd] entry is written into removeData/removeContent AND
        # re-inserted at the tail, so it is active, not OFF. Anything the insert
        # groups add back is excluded from the disabled labeling.
        inserted = set()
        for items in result.grouped_data.values():
            inserted.update(items)
        for items in result.grouped_plugins.values():
            inserted.update(items)
        off_total = 0
        replaced_total = 0

        for title, sim, base, off, is_path in (
            ("Paths", result.sim_data, result.base_data_raw, off_d, True),
            ("Plugins", result.sim_plugins, result.base_plugins, off_p, False),
        ):
            store = Gtk.ListStore(str, str, str, str, str)
            tree = Gtk.TreeView(model=store)
            tree.get_selection().set_mode(Gtk.SelectionMode.NONE)
            # yalign 0 keeps the number and the tag level with the first line of a
            # two-line REPLACED entry instead of centring them across both.
            ir = Gtk.CellRendererText()
            ir.set_property("xalign", 1.0)
            ir.set_property("yalign", 0.0)
            ic = Gtk.TreeViewColumn("#", ir, text=0, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            ic.set_min_width(56)
            tree.append_column(ic)
            tr = Gtk.CellRendererText()
            tr.set_property("yalign", 0.0)
            tc = Gtk.TreeViewColumn("Tag", tr, text=1, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            tc.set_min_width(96)
            tree.append_column(tc)
            nr = StrikeCellRenderer()
            nc = Gtk.TreeViewColumn("Entry", nr, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            nc.set_cell_data_func(nr, _entry_lines)
            nc.set_expand(True)
            nc.set_resizable(True)
            tree.append_column(nc)

            base_set = set(base)
            insert_bg = C.get("row_ok") or _row_tint(tree, C["ok"])

            def display(value):
                if not is_path:
                    return value
                text = short_path(value, app.root_dir)
                # INSERT already says this is a custom mod, so the marker prefix
                # carries no information here and only eats column width.
                marker = "custom/umo/"
                if text.startswith(marker):
                    return text[len(marker) :]
                return text

            n = 0
            for item in sim:
                n += 1
                shown = display(item)
                if is_path:
                    hit = removed.data_hit(item) or removed.data_hit(shown)
                else:
                    hit = removed.plugin_hit(item)
                if item in off:
                    tag, fg, bg = "OFF", C["bad"], C["row_bad"]
                    entry = shown
                    off_total += 1
                elif item in replaces:
                    tag, fg, bg = "REPLACED", C["info"], C["row_info"]
                    other = replaces[item]
                    if isinstance(other, (list, tuple, set)):
                        others = [display(o) for o in other]
                    else:
                        others = [display(other)]
                    # The map may be keyed either way round; whichever side is a
                    # base path is the original that gets struck through.
                    if item in base_set:
                        old_lines, new_line = [shown], "  ".join(others)
                    else:
                        old_lines, new_line = others, shown
                    entry = "%s\n%s" % ("  ".join(old_lines), new_line)
                    replaced_total += 1
                elif hit and item in base_set and item not in inserted:
                    tag, fg, bg = "OFF", C["bad"], C["row_bad"]
                    entry = shown
                    off_total += 1
                elif item in base_set and item in inserted and (
                    item in result.data_hard if is_path
                    else item.lower() in result.plugin_hard
                ):
                    # Relocated by a hard [NearEnd]: stripped from the base
                    # position and re-inserted at the tail, even in a dry-run.
                    tag, fg, bg = "MOVED", C["info"], C["row_info"]
                    entry = shown
                elif item in base_set:
                    tag, fg, bg = "BASE", None, None
                    entry = shown
                else:
                    tag, fg, bg = "INSERT", C["ok"], insert_bg
                    entry = shown
                store.append([str(n), tag, entry, fg, bg])
            nb.append_page(scrolled(tree), Gtk.Label(label=title))

        notes = []
        if off_total:
            notes.append(
                "%d entry(ies) are OFF: switched off in the tracked custom lists or by "
                "removeData/removeContent in the customization file, so momw-configurator "
                "drops them when it writes the config." % off_total
            )
        if replaced_total:
            notes.append(
                "%d REPLACED row(s) show the original path struck through above the path "
                "that takes its place." % replaced_total
            )
        if notes:
            summary_note.set_text(" ".join(notes))
            summary_note.show()

        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_monospace(True)
        view.set_left_margin(8)
        view.set_top_margin(6)
        view.get_buffer().set_text(result.toml)
        nb.append_page(scrolled(view), Gtk.Label(label="TOML"))
        area.pack_start(nb, True, True, 0)
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()
