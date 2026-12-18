"""One small confirmation before rules, custom data paths and base paths adapt."""

import os

import cairo
from gi.repository import Gdk, GLib, Gtk, Pango

from gui.icons import button_image
from gui.strike import StrikeCellRenderer
from gui.widgets import ADAPT_BODY_WIDTH, ADAPT_TABLE_WIDTH, dim, menu_item, vbox
from momw_integrator.text import plural
from momw_integrator.theme import DIM_FG_ALPHA

# Status order per field; the live wording lives in REASON_DETAILS below.
DATA_PROBLEMS = ("needs_prefix", "ambiguous", "moved", "missing")
CONTENT_PROBLEMS = ("case", "missing")
PATH_PROBLEMS = ("moved", "missing", "empty")
INSERT_PROBLEMS = ("missing", "duplicate")
BASE_PROBLEMS = ("moved",)

ACTIONS = {
    ("removeData", "needs_prefix"): ("add category", False),
    ("removeData", "ambiguous"): ("choose target", False),
    ("removeData", "moved"): ("re-point", False),
    ("removeData", "missing"): ("remove", True),
    ("removeContent", "case"): ("fix spelling", False),
    ("removeContent", "missing"): ("remove", True),
    ("data", "moved"): ("re-point", False),
    ("data", "missing"): ("forget", True),
    ("data", "empty"): ("forget", True),
    ("insert", "missing"): ("remove line", True),
    ("insert", "duplicate"): ("remove line", True),
    ("base", "moved"): ("re-point", False),
}
REASON_DETAILS = {
    ("removeData", "needs_prefix"): "bare folder name, category missing",
    ("removeData", "ambiguous"): "several folders match, choose one",
    ("removeData", "moved"): "folder moved inside the mod",
    ("removeData", "missing"): "no folder on disk",
    ("removeContent", "case"): "spelling differs from disk",
    ("removeContent", "missing"): "no plugin on disk",
    ("data", "moved"): "folder was renamed",
    ("data", "missing"): "folder was deleted",
    ("data", "empty"): "folder is empty",
    ("insert", "missing"): "data folder or plugin no longer on disk",
    ("insert", "duplicate"): "plugin already in the base content list; the "
    "configurator would write it twice",
    ("base", "moved"): "base folder moved inside the mod",
}

# The per-field tally line is gone: the group headings already carry those counts.
# Its height moved into the table so the dialog keeps the footprint it had.
TABLE_HEIGHT = 268
DIALOG_WIDTH = 607
LABEL_CHARS = 56
COLUMN_BASE_WIDTH = 250
ENTRY_LIMIT = 40
BECOMES_LIMIT = 30
BASE_PAD = 2
MARKER_WIDTH = 18
MARKER_HEIGHT = 16
STRIKE_REMOVED = True
VALUE_KEYS = ("value", "rule", "path", "name", "entry", "old")
TARGET_KEYS = ("proposal", "new", "target", "to", "replacement")
STRUCTURAL_MARKERS = ("custom", "umo")

OK_TOOLTIP = (
    "Rewrite the rules and custom data paths from what is on disk; "
    "point-replace moved base folders in openmw.cfg, the baseline snapshots "
    "and every existing record naming them. A .bak copy of the TOML is "
    "written first."
)
OK_BLOCKED_TOOLTIP = (
    "Confirm the choice for every row that demands one (several matches, or "
    "no plugin evidence for the move) first: right-click the row and pick a "
    "target via Choose target."
)


def root_markers():
    """Pack slugs worth shortening paths at: catalog cache + installed folders.

    Display only; custom and umo stay structural markers.
    """
    from momw_integrator import momw_api
    from momw_integrator.settings import Settings

    markers = set(STRUCTURAL_MARKERS)
    markers.update(momw_api.catalog() or {})
    mods_dir = Settings()["mods_dir"]
    if mods_dir and os.path.isdir(mods_dir):
        markers.update(
            name for name in os.listdir(mods_dir)
            if os.path.isdir(os.path.join(mods_dir, name))
        )
    return markers
FIELD_ORDER = (
    ("removeData", DATA_PROBLEMS),
    ("removeContent", CONTENT_PROBLEMS),
    ("data", PATH_PROBLEMS),
    ("insert", INSERT_PROBLEMS),
    ("base", BASE_PROBLEMS),
)
SKIP_ICONS = ("window-close-symbolic", "window-close", "process-stop-symbolic")
APPLY_ICONS = ("document-save-symbolic", "document-save", "emblem-ok-symbolic")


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
    cr.set_source_rgba(*_theme_color("theme_fg_color", DIM_FG_ALPHA))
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


ARROW_OPEN = _arrow(True)
ARROW_SHUT = _arrow(False)
GLYPH_GONE = _glyph_remove()
GLYPH_EDIT = _glyph_rewrite()


def _set_button_icon(button, names):
    theme = Gtk.IconTheme.get_default()
    for name in names:
        if theme.has_icon(name):
            button_image(button, name, position=Gtk.PositionType.LEFT)
            return


def _short(value, limit=46, markers=None):
    if markers is None:
        markers = root_markers()
    text = str(value).replace("\\", "/")
    parts = [p for p in text.split("/") if p]
    for i, part in enumerate(parts):
        if part in markers and i + 1 < len(parts):
            parts = parts[i + 1 :]
            break
    else:
        if text.startswith("/") and len(parts) > 3:
            parts = parts[-3:]
    out = "/".join(parts)
    dropped = False
    while len(out) > limit and len(parts) > 2:
        parts = parts[1:]
        dropped = True
        out = (".../" if dropped else "") + "/".join(parts)
    return out


def _pick(record, keys):
    for key in keys:
        if record.get(key):
            return record[key]
    return ""


def _is_removal(record):
    return ACTIONS.get((record.get("field"), record.get("status")), ("", False))[1]


def _needs_choice(record):
    """An explicit target is owed: several matches, or no plugin evidence."""
    return len(record.get("candidates") or []) > 1 or bool(record.get("needs_choice"))


def _outcome(record, markers=None):
    verb, destructive = ACTIONS.get(
        (record.get("field"), record.get("status")), ("rewrite", False)
    )
    old = _pick(record, VALUE_KEYS)
    new = _pick(record, TARGET_KEYS)
    if _needs_choice(record) and not new:
        return "<i>choose target</i>"
    if new and new != old:
        return GLib.markup_escape_text(_short(new, BECOMES_LIMIT, markers))
    return "<i>%s</i>" % GLib.markup_escape_text(verb)


def _detail(record):
    return REASON_DETAILS.get(
        (record.get("field"), record.get("status")), "differs from disk"
    )


def _tooltip(record):
    old = _pick(record, VALUE_KEYS)
    new = _pick(record, TARGET_KEYS)
    verb, _ = ACTIONS.get(
        (record.get("field"), record.get("status")), ("rewrite", False)
    )
    lines = [str(old), "Reason: " + _detail(record), "Action: " + verb]
    if new and new != old:
        lines.append("Becomes: " + str(new))
    candidates = record.get("candidates") or []
    if _needs_choice(record):
        lines.append(
            "Matches: %s - right-click to choose" % plural(len(candidates), "folder")
        )
        lines.extend(str(c) for c in candidates)
    return "\n".join(lines)


class RuleAdaptDialog(Gtk.Dialog):
    """Entry / Becomes with action markers, fixed footprint, two buttons."""

    def __init__(self, app, problems):
        super().__init__(
            title="Adapt Customizations", transient_for=app.win, modal=True
        )
        self.set_default_size(DIALOG_WIDTH, -1)
        self.set_resizable(False)

        # Own copies: a per-row choice must not mutate the cached rule_report
        # records the dismiss signature is built from. Rows owing an explicit
        # choice (several matches, or no plugin evidence) start UNCHOSEN: the
        # silent shallowest default is gone (brief 55), an unchosen row is
        # skipped by Apply, never auto-applied.
        records = [dict(r) for r in problems]
        for record in records:
            if _needs_choice(record):
                record["proposal"] = ""
        self.records = records
        skip = self.add_button("Skip", Gtk.ResponseType.CANCEL)
        skip.set_tooltip_text("Leave the customization file untouched")
        _set_button_icon(skip, SKIP_ICONS)
        ok = self.add_button("Adapt rules", Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")
        _set_button_icon(ok, APPLY_ICONS)
        self._ok_button = ok
        self._refresh_ok()

        self.markers = root_markers()
        self.groups = {}
        for record in records:
            self.groups.setdefault(record.get("field"), []).append(record)
        self.expanded = set(self.groups)
        self.rows = []
        self._last_key = None
        self._last_time = 0

        area = self.get_content_area()
        box = vbox(spacing=10)
        box.set_border_width(16)
        box.set_size_request(ADAPT_BODY_WIDTH, -1)

        head = Gtk.Label(xalign=0.0)
        head.set_line_wrap(True)
        head.set_max_width_chars(LABEL_CHARS)
        head.set_markup(
            '<span size="large" weight="bold">%s</span>'
            % GLib.markup_escape_text(
                plural(len(records), "entry", "entries")
                + (" needs" if len(records) == 1 else " need")
                + " attention"
            )
        )
        box.pack_start(head, False, False, 0)

        note = dim(
            "Rules and custom data paths are rewritten from what is on disk; "
            "a moved base folder is point-replaced in openmw.cfg and the "
            "baseline snapshots, and every existing record naming it follows "
            "- TOML entries included, no new ones created. A .bak copy of the "
            "TOML is written first. Hover for full paths, right-click to copy "
            "or choose a target, click an arrow to collapse a group.",
            wrap=True,
        )
        note.set_max_width_chars(LABEL_CHARS)
        box.pack_start(note, False, False, 0)

        self.store = Gtk.ListStore(str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_headers_visible(True)
        self.tree.set_enable_search(False)
        self.tree.set_show_expanders(False)
        self.tree.set_level_indentation(0)
        self.tree.set_tooltip_column(2)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
        self.tree.connect("button-press-event", self._on_press)
        self.tree.connect("key-press-event", self._on_key)
        self.tree.connect("row-activated", lambda *_: True)

        self.marker_cell = Gtk.CellRendererPixbuf()
        self.marker_cell.set_fixed_size(MARKER_WIDTH, MARKER_HEIGHT)
        self.marker_cell.set_property("xpad", BASE_PAD)
        # Shared hairline renderer: markup is not interpreted here, so bold and
        # strike are set as properties rather than wrapped around the text.
        self.entry_cell = StrikeCellRenderer()

        self.entry_col = Gtk.TreeViewColumn("Entry")
        self.entry_col.pack_start(self.marker_cell, False)
        self.entry_col.pack_start(self.entry_cell, True)
        self.entry_col.set_cell_data_func(self.marker_cell, self._marker_state)
        self.entry_col.set_cell_data_func(self.entry_cell, self._entry_state)
        self.entry_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        self.entry_col.set_fixed_width(COLUMN_BASE_WIDTH)
        self.entry_col.set_min_width(120)
        self.entry_col.set_expand(True)
        self.tree.append_column(self.entry_col)

        self.out_cell = Gtk.CellRendererText()
        self.out_cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        out_col = Gtk.TreeViewColumn("Becomes", self.out_cell)
        out_col.set_cell_data_func(self.out_cell, self._out_state)
        out_col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        out_col.set_fixed_width(COLUMN_BASE_WIDTH)
        out_col.set_min_width(120)
        out_col.set_expand(True)
        self.tree.append_column(out_col)

        self._rebuild()

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.set_propagate_natural_height(False)
        scroll.set_min_content_height(TABLE_HEIGHT)
        scroll.set_max_content_height(TABLE_HEIGHT)
        scroll.set_size_request(ADAPT_TABLE_WIDTH, TABLE_HEIGHT)
        scroll.add(self.tree)
        box.pack_start(scroll, False, False, 0)

        area.pack_start(box, True, True, 0)
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

    def _rebuild(self):
        self.store.clear()
        self.rows = []
        for field, table in FIELD_ORDER:
            rows = self.groups.get(field)
            if not rows:
                continue
            count = plural(len(rows), "entry", "entries")
            verb = "needs" if len(rows) == 1 else "need"
            gone = sum(1 for r in rows if _is_removal(r))
            self.store.append(
                [
                    field,
                    count,
                    "%s: %s %s attention, %s"
                    % (field, count, verb, plural(gone, "removal")),
                ]
            )
            self.rows.append({"group": True, "key": field, "record": None})
            if field not in self.expanded:
                continue
            ordered = sorted(
                rows,
                key=lambda r: (
                    list(table).index(r["status"])
                    if r.get("status") in table
                    else len(table)
                ),
            )
            for record in ordered:
                self.store.append(
                    [
                        _short(_pick(record, VALUE_KEYS), ENTRY_LIMIT, self.markers),
                        _outcome(record, self.markers),
                        _tooltip(record),
                    ]
                )
                self.rows.append({"group": False, "key": field, "record": record})

    def _row_at(self, model, iterator):
        index = model.get_path(iterator).get_indices()[0]
        return (
            self.rows[index]
            if index < len(self.rows)
            else {"group": False, "record": None}
        )

    def _marker_state(self, _column, cell, model, iterator, _data):
        row = self._row_at(model, iterator)
        if row["group"]:
            cell.set_property(
                "pixbuf", ARROW_OPEN if row["key"] in self.expanded else ARROW_SHUT
            )
        elif row["record"] is not None:
            cell.set_property(
                "pixbuf", GLYPH_GONE if _is_removal(row["record"]) else GLYPH_EDIT
            )
        else:
            cell.set_property("pixbuf", None)

    def _entry_state(self, column, cell, model, iterator, data):
        row = self._row_at(model, iterator)
        removed = (
            STRIKE_REMOVED
            and not row["group"]
            and row["record"] is not None
            and _is_removal(row["record"])
        )
        cell.lines = [model.get_value(iterator, 0)]
        cell.strike_first = bool(removed)
        cell.bold = bool(row["group"])
        self._padding(column, cell, model, iterator, data)

    def _out_state(self, column, cell, model, iterator, data):
        row = self._row_at(model, iterator)
        text = model.get_value(iterator, 1)
        cell.set_property(
            "markup",
            "<b>%s</b>" % GLib.markup_escape_text(text) if row["group"] else text,
        )
        self._padding(column, cell, model, iterator, data)

    def _padding(self, _column, cell, model, iterator, _data):
        row = self._row_at(model, iterator)
        cell.set_property("ypad", 5 if row["group"] else 2)
        cell.set_property("xpad", BASE_PAD)

    def _toggle(self, key):
        if key in self.expanded:
            self.expanded.discard(key)
        else:
            self.expanded.add(key)
        self._rebuild()

    def _candidate_menu(self, record):
        menu = Gtk.Menu()
        for cand in record.get("candidates") or []:
            menu.append(
                menu_item(
                    _short(cand, ENTRY_LIMIT, self.markers),
                    self._choose,
                    args=(record, cand),
                    tip=str(cand),
                )
            )
        return menu

    def _choose(self, _item, record, cand):
        record["proposal"] = cand
        self._rebuild()
        self._refresh_ok()

    def _refresh_ok(self):
        """OK stays blocked until every choice-owing row has a chosen target."""
        unchosen = any(
            _needs_choice(r) and not r.get("proposal")
            for r in self.records
        )
        self._ok_button.set_sensitive(bool(self.records) and not unchosen)
        self._ok_button.set_tooltip_text(
            OK_BLOCKED_TOOLTIP if unchosen else OK_TOOLTIP
        )

    def _on_key(self, tree, event):
        if event.keyval not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            return False
        model, paths = tree.get_selection().get_selected_rows()
        if not paths:
            return False
        index = paths[0].get_indices()[0]
        if index >= len(self.rows):
            return False
        if self.rows[index]["group"]:
            self._toggle(self.rows[index]["key"])
            return True
        record = self.rows[index]["record"]
        if record is not None and _needs_choice(record):
            menu = self._candidate_menu(record)
            menu.show_all()
            menu.popup_at_pointer(event)
            return True
        return False

    def _on_press(self, tree, event):
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if event.button == 3:
            if hit:
                tree.get_selection().select_path(hit[0])
                self._context_menu(hit[0], event)
            return True
        if event.button != 1 or not hit:
            return False
        path, column, cell_x, _cell_y = hit
        index = path.get_indices()[0]
        if index >= len(self.rows):
            return False
        row = self.rows[index]
        if not row["group"]:
            record = row["record"]
            if (
                record is not None
                and _needs_choice(record)
                and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
            ):
                menu = self._candidate_menu(record)
                menu.show_all()
                menu.popup_at_pointer(event)
                return True
            return False
        on_arrow = column is self.entry_col and cell_x <= MARKER_WIDTH + 6
        double = event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
        if not (on_arrow or double):
            return False
        if row["key"] == self._last_key and event.time - self._last_time < 320:
            return True
        self._last_key, self._last_time = row["key"], event.time
        self._toggle(row["key"])
        return True

    def _context_menu(self, path, event):
        index = path.get_indices()[0]
        if index >= len(self.rows):
            return
        row = self.rows[index]
        record = row["record"]
        menu = Gtk.Menu()

        def add(label, payload):
            if not payload:
                return
            menu.append(menu_item(label, self._copy, args=(str(payload),)))

        if record is None:
            add("Copy group name", row["key"])
        else:
            add("Copy entry", _pick(record, VALUE_KEYS))
            add("Copy target", _pick(record, TARGET_KEYS))
            add("Copy details", _tooltip(record))
            if _needs_choice(record):
                item = menu_item("Choose target")
                item.set_submenu(self._candidate_menu(record))
                menu.append(item)
        if not menu.get_children():
            return
        menu.show_all()
        menu.popup_at_pointer(event)

    @staticmethod
    def _copy(_item, text):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
