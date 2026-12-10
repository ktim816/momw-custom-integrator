"""WYSIWYG TOML preview page for the Sort result dialog (brief 43).

One text source: the indent select regenerates result.toml through the SAME
build_toml the pipeline ran, and Apply writes result.toml verbatim. Owner
decisions (12-08, replace the brief's hunk-only unified diff): render in .diff
format but with FULL context - the entire result file is visible, every line
prefixed (" " untouched, "+" generated, "-" removed base line), and no --- /
+++ / @@ service headers. The mark owns a column with one equal space on
each side (owner 12-08, GitLab look); stripping the three-char prefix yields
the exact file bytes. The "+" marks are STRUCTURAL (the auto insert
section plus the removal-array items the generation writes), so they survive
an idempotent re-sort whose base already equals the result. Whitespace-only
changes are NOT diff events (owner 12-08): lines match left-stripped, so an
indent switch reformats in place without "-" lines or duplicates. The
applied bytes are the diff's result side (context + "+" lines, prefix
stripped). Removed lines carry a red paragraph band instead of a strike
(owner 12-08); inserted lines a green one, and the whole line's text takes
the band hue so insertions mirror removals (owner 12-08). Syntax
colours come from momw_integrator.syntax_schemes (role -> colour data); the
offered family follows the MEASURED theme luminance, never the theme name.
Both selects persist through Settings (settings.json); first-run default is 2.
The editor chrome (read-only view, GitLab-style dual old/new diff-number
gutter: "-" rows carry only the old number, truly new "+" rows only the new
one, context rows both; a structural "+" on an unchanged line keeps both -
numbers follow the true diff, not the mark; owner 12-08) is GtkSourceView 3 -
owner 12-08 lifted the brief's no-new-dependency ban for it;
packaging declares gir1.2-gtksource-3.0 / builds the gtksourceview module.
"""

import difflib
import re

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkSource", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, GtkSource, PangoCairo  # noqa: E402

from gui.icons import gtk_settings  # noqa: E402
from gui.widgets import dim, scrolled  # noqa: E402
from momw_integrator import syntax_schemes as syn  # noqa: E402
from momw_integrator.config import TOML_PATH  # noqa: E402
from momw_integrator.theme import FOLD_MARK_ALPHA  # noqa: E402
from momw_integrator.toml_writer import AUTO_MARKER, build_toml  # noqa: E402

_INDENT_LABELS = (("2", "2 spaces"), ("4", "4 spaces"), ("8", "8 spaces"),
                  ("2tab", "2 tabs"), ("4tab", "4 tabs"), ("8tab", "8 tabs"))

_KEY = re.compile(r"([A-Za-z0-9_.-]+)\s*=")
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_LITERAL = re.compile(r"'[^']*'")
_SCAN = re.compile(r'"(?:[^"\\]|\\.)*"|\'[^\']*\'|[\[\],=]|#')


def _pack_spans(lines):
    """(listName, lo, hi) per [[Customizations]] block, in file order. hi is
    the next plain heading (or len); a block without a listName yields None.
    The single span source for the generation marks and the pack selector."""
    heads = [i for i, l in enumerate(lines)
             if re.match(r"^\[\[Customizations\]\][ \t]*$", l)]
    out = []
    for k, lo in enumerate(heads):
        hi = heads[k + 1] if k + 1 < len(heads) else len(lines)
        name = None
        for j in range(lo + 1, hi):
            m = re.match(r"\s*listName\s*=\s*[\"']([^\"']+)", lines[j])
            if m:
                name = m.group(1)
                break
        out.append((name, lo, hi))
    return out


def _hex(r, g, b):
    return "#%02x%02x%02x" % (
        max(0, min(255, round(r * 255))),
        max(0, min(255, round(g * 255))),
        max(0, min(255, round(b * 255))),
    )


def line_body(buf, i):
    """Line text without the diff prefix."""
    it = buf.get_iter_at_line(i)
    en = it.copy()
    en.forward_to_line_end()
    t = buf.get_text(it, en, False)
    return t[3:] if t[1:2] in (" ", "+", "-") else t


def _rgb(hexstr):
    c = Gdk.RGBA()
    c.parse(hexstr)
    return (c.red, c.green, c.blue)


def _band(base, hue_hex, fraction):
    hue = Gdk.RGBA()
    hue.parse(hue_hex)
    return _hex(
        base.red + (hue.red - base.red) * fraction,
        base.green + (hue.green - base.green) * fraction,
        base.blue + (hue.blue - base.blue) * fraction,
    )


class _DiffNumberColumn(GtkSource.GutterRenderer):
    """One old/new diff-number column, GitLab style (owner 12-08).

    GutterRendererText never refreshes its size from query-data markup in
    GtkSourceView 3, so the column draws itself and owns its width.
    """

    def __init__(self, preview, slot):
        super().__init__()
        self._preview = preview
        self._slot = slot
        self.set_padding(4, 0)
        self.set_alignment_mode(GtkSource.GutterRendererAlignmentMode.CELL)

    def do_draw(self, cr, background_area, cell_area, start, _end, _state):
        p = self._preview
        line = start.get_line()
        nums = p._numbers[line] if line < len(p._numbers) else (0, 0)
        mark_it = start.copy()
        mark_it.forward_char()
        prefix = mark_it.get_char()
        style = p._gutter_style
        if prefix in ("-", "+"):
            cr.set_source_rgb(*_rgb(
                style["delete_band" if prefix == "-" else "insert_band"]))
            cr.rectangle(background_area.x, background_area.y,
                         background_area.width, background_area.height)
            cr.fill()
        num = nums[self._slot]
        if not num:
            return
        hue = style["context"]
        if prefix in ("-", "+"):
            hue = style["delete" if prefix == "-" else "insert"]
        layout = p.view.create_pango_layout(str(num))
        w, h = layout.get_pixel_size()
        cr.set_source_rgb(*_rgb(hue))
        cr.move_to(cell_area.x + cell_area.width - w,
                   cell_area.y + (cell_area.height - h) // 2)
        PangoCairo.show_layout(cr, layout)


class TomlPreview(Gtk.Box):
    """TOML tab: select row top-right, diff + syntax-highlighted view below."""

    def __init__(self, app, result):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.app = app
        self.result = result
        self.settings = app.settings
        self._in_block = ""
        self._theme_handler = None

        prefs = self.settings.toml_preview()
        self.indent_key = prefs["indent"]
        self.scheme_name = syn.resolve(prefs["scheme"], self._family())

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_margin_top(4)
        row.set_margin_end(4)
        row.pack_start(Gtk.Box(), True, True, 0)
        row.pack_start(dim("Pack"), False, False, 0)
        self.pack_combo = Gtk.ComboBoxText()
        for name, _lo, _hi in _pack_spans(self.result.toml.splitlines()):
            if name:
                self.pack_combo.append(name, name)
        self.pack_combo.set_active_id(self.result.list_name)
        self.pack_combo.set_tooltip_text(
            "Jump to a pack's [[Customizations]] section in the preview."
        )
        self.pack_combo.connect("changed", self._on_pack)
        row.pack_start(self.pack_combo, False, False, 0)
        row.pack_start(dim("Indent"), False, False, 0)
        self.indent_combo = Gtk.ComboBoxText()
        for key, label in _INDENT_LABELS:
            self.indent_combo.append(key, label)
        self.indent_combo.set_active_id(self.indent_key)
        self.indent_combo.set_tooltip_text(
            "Whitespace before generated array items. The preview is exactly "
            "what Apply writes."
        )
        row.pack_start(self.indent_combo, False, False, 0)
        row.pack_start(dim("Scheme"), False, False, 0)
        self.scheme_combo = Gtk.ComboBoxText()
        self._fill_schemes()
        self.scheme_combo.set_tooltip_text(
            "Syntax colours. Offered schemes follow the measured theme "
            "brightness (light/dark family)."
        )
        row.pack_start(self.scheme_combo, False, False, 0)
        self.pack_start(row, False, False, 0)

        self.view = GtkSource.View()
        # Owner 12-08: GitLab-style dual numbers (old | new), not the
        # built-in single counter over the merged buffer.
        self._numbers = []
        self._digits = 1
        self._gutter_style = {}
        gutter = self.view.get_gutter(Gtk.TextWindowType.LEFT)
        self._num_columns = []
        for slot in (0, 1):
            col = _DiffNumberColumn(self, slot)
            gutter.insert(col, slot)
            self._num_columns.append(col)
        # Owner 12-08: a tab renders as wide as 2 spaces, not the Pango
        # default 8 (2 tabs must not read as 8 tabs).
        self.view.set_tab_width(2)
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_monospace(True)
        self.view.set_top_margin(6)
        self.pack_start(scrolled(self.view), True, True, 0)

        buf = self.view.get_buffer()
        for role in ("comment", "heading", "key", "string", "punct"):
            buf.create_tag(role)
        buf.create_tag("insert")
        buf.create_tag("delete")
        buf.create_tag("folded", invisible=True)
        self._regions = []
        self._folded = set()
        self.view.connect("button-press-event", self._on_click)
        self.view.connect_after("draw", self._draw_fold_marks)

        self.indent_combo.connect("changed", self._on_indent)
        self._scheme_handler = self.scheme_combo.connect(
            "changed", self._on_scheme)
        settings = gtk_settings()
        if settings is not None:
            self._theme_handler = settings.connect(
                "notify::gtk-theme-name", self._on_theme)
        self.connect("destroy", self._on_destroy)

        if self.scheme_name != prefs["scheme"]:
            self.settings.set_toml_preview("scheme", self.scheme_name)
        self._regenerate()
        self._restyle()
        self._render()
        # Open on the active pack's span so the generated inserts are what the
        # owner sees first; the indent select formats array whitespace
        # file-wide. Map fires after the tab's first size-allocate, when
        # scrolling works.
        self._map_handler = self.view.connect("map", self._on_map)

    # ---- theme family ----
    def _family(self):
        ctx = Gtk.StyleContext()
        found, bg = ctx.lookup_color("theme_bg_color")
        if not found:
            raise RuntimeError("theme token undefined: theme_bg_color")
        return syn.family(syn.luminance((bg.red, bg.green, bg.blue)))

    def _base_color(self):
        ctx = Gtk.StyleContext()
        found, base = ctx.lookup_color("theme_base_color")
        if not found:
            raise RuntimeError("theme token undefined: theme_base_color")
        return base

    def _gutter_base_color(self):
        ctx = Gtk.StyleContext()
        found, bg = ctx.lookup_color("theme_bg_color")
        if not found:
            raise RuntimeError("theme token undefined: theme_bg_color")
        return bg

    def _fill_schemes(self):
        fam = self._family()
        for name in syn.offered(fam):
            self.scheme_combo.append(name, name)
        self.scheme_combo.set_active_id(syn.resolve(self.scheme_name, fam))

    # ---- WYSIWYG regeneration ----
    def _regenerate(self):
        self.result.toml = build_toml(
            self.result.grouped_data, self.result.grouped_plugins,
            self.result.unresolved,
            remove_data=self.result.remove_data,
            remove_content=self.result.remove_content,
            list_name=self.result.list_name,
            indent=syn.INDENTS[self.indent_key],
        )

    # ---- rendering ----
    def _generated_lines(self):
        """Line indices the generation writes: the active pack's auto insert
        section (up to the next pack's plain heading) plus the removal-array
        items it adds. Structural, not diff-vs-base: an idempotent re-sort keeps
        the marks. Scoped to the selected pack's span: the file holds one block
        per pack, each with its own AUTO marker, and the first marker in the
        file belongs to whichever pack sorts first, not the selected one."""
        lines = self.result.toml.splitlines()
        marked = set()
        span = next(((lo, hi) for name, lo, hi in _pack_spans(lines)
                     if name == self.result.list_name), None)
        if span is None:
            return marked
        lo, hi = span
        start = next((i for i in range(lo, hi)
                      if lines[i].strip() == AUTO_MARKER), None)
        if start is not None:
            marked.update(range(start, hi))
        removals = set(self.result.remove_data) | set(self.result.remove_content)
        in_array = False
        for i in range(lo, hi):
            s = lines[i].strip()
            if re.match(r"^(removeData|removeContent)\s*=\s*\[", s):
                in_array = not s.endswith("]")
                continue
            if in_array:
                if s.startswith("]"):
                    in_array = False
                elif s.startswith('"') and s.strip(',').strip('"') in removals:
                    marked.add(i)
        return marked

    def _render(self):
        base = TOML_PATH.read_text("utf-8") if TOML_PATH.exists() else ""
        result = self.result.toml
        generated = self._generated_lines()
        base_lines = base.splitlines(keepends=True)
        result_lines = result.splitlines(keepends=True)
        # Owner 12-08: re-indenting is formatting, not a diff event. Match on
        # left-stripped lines so an indent change updates array lines in place
        # instead of a "-" line plus a duplicate at the new indent.
        matcher = difflib.SequenceMatcher(
            None, [l.lstrip() for l in base_lines],
            [l.lstrip() for l in result_lines], autojunk=False)
        out = []
        numbers = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag in ("delete", "replace"):
                for i in range(i1, i2):
                    out.append(" - " + base_lines[i])
                    numbers.append((i + 1, 0))
            if tag != "delete":
                for j in range(j1, j2):
                    out.append(" " + ("+" if j in generated else " ")
                               + " " + result_lines[j])
                    numbers.append((i1 + j - j1 + 1 if tag == "equal" else 0,
                                    j + 1))
        self._numbers = numbers
        self._digits = max(len(str(len(base_lines))),
                           len(str(len(result_lines))), 1)
        self._sync_gutter_size()
        buf = self.view.get_buffer()
        buf.set_text("".join(out))
        self._in_block = ""
        for i in range(buf.get_line_count()):
            start = buf.get_iter_at_line(i)
            end = start.copy()
            end.forward_to_line_end()
            text = buf.get_text(start, end, False)
            off = start.get_offset()
            if not text:
                continue
            if text[1] == "+":
                self._tag(buf, "insert", off, off + len(text))
                # Syntax tags stay applied but invisible: the insert tag
                # outranks them (added later) and paints the whole line.
                # _tag_content must keep running so _in_block tracks
                # insertBlock spans across context lines.
                self._tag_content(buf, text[3:], off + 3)
            elif text[1] == "-":
                self._tag(buf, "delete", off, off + len(text))
            else:
                self._tag_content(buf, text[3:], off + 3)
        self._regions = self._fold_regions()
        self._apply_folds()

    def _sync_gutter_size(self):
        width = self.view.create_pango_layout("0" * self._digits).get_pixel_size()[0]
        for col in self._num_columns:
            col.set_size(width)
            col.queue_draw()

    # ---- folding (view-only; buffer bytes never change) ----
    def _fold_regions(self):
        """(head, end) buffer line spans: pack/insert headings, multi-line
        arrays and insertBlock bodies. end is exclusive."""
        buf = self.view.get_buffer()
        heads = []
        for i in range(buf.get_line_count()):
            t = line_body(buf, i)
            if re.match(r"^\[\[Customizations(\.insert)?\]\]", t):
                heads.append((i, "head"))
            elif t.rstrip().endswith('"""') and t.count('"""') == 1:
                heads.append((i, "block"))
            elif re.match(r"^[A-Za-z0-9_.-]+\s*=\s*\[", t) \
                    and not t.rstrip().endswith("]"):
                heads.append((i, "array"))
        regions = []
        for n, (start, kind) in enumerate(heads):
            if kind == "head":
                end = heads[n + 1][0] if n + 1 < len(heads) else buf.get_line_count()
            elif kind == "block":
                end = start + 1
                while end < buf.get_line_count():
                    if '"""' in line_body(buf, end):
                        end += 1
                        break
                    end += 1
            else:
                end = start + 1
                while end < buf.get_line_count():
                    if line_body(buf, end).strip().startswith("]"):
                        end += 1
                        break
                    end += 1
            if end > start + 1:
                regions.append((start, end))
        return regions

    def _apply_folds(self):
        buf = self.view.get_buffer()
        buf.remove_tag_by_name("folded", buf.get_start_iter(), buf.get_end_iter())
        for start, end in self._regions:
            if start in self._folded:
                s = buf.get_iter_at_line(start + 1)
                e = buf.get_iter_at_line(end)
                buf.apply_tag_by_name("folded", s, e)
        self.view.queue_draw()

    def _toggle_fold(self, head):
        if head in self._folded:
            self._folded.discard(head)
        else:
            self._folded.add(head)
        self._apply_folds()

    def _on_click(self, view, event):
        bx, by = view.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(event.x), int(event.y))
        it = view.get_iter_at_location(bx, by)[1]
        line = it.get_line()
        for start, _end in self._regions:
            if start == line:
                self._toggle_fold(line)
                return True
        return False

    def _draw_fold_marks(self, view, cr):
        """Trailing ellipsis on folded heads; decoration only."""
        if not self._folded:
            return
        buf = view.get_buffer()
        ctx = view.get_style_context()
        found, fg = ctx.lookup_color("theme_fg_color")
        if not found:
            return
        cr.set_source_rgba(fg.red, fg.green, fg.blue, FOLD_MARK_ALPHA)
        cr.select_font_face("Monospace", 0, 0)
        cr.set_font_size(12)
        ascent = cr.font_extents()[0]
        rect = view.get_visible_rect()
        for start, _end in self._regions:
            if start not in self._folded:
                continue
            it = buf.get_iter_at_line(start)
            y, _h = view.get_line_yrange(it)
            if y < rect.y - 20 or y > rect.y + rect.height:
                continue
            end = it.copy()
            end.forward_to_line_end()
            loc = view.get_iter_location(end)
            wx, wy = view.buffer_to_window_coords(
                Gtk.TextWindowType.WIDGET, loc.x, loc.y)
            cr.move_to(wx + 6, wy + ascent)
            cr.show_text("...")

    def _on_map(self, view):
        view.disconnect(self._map_handler)
        GLib.idle_add(self._scroll_to_pack, self.result.list_name)

    def _on_pack(self, combo):
        name = combo.get_active_id()
        if name is not None:
            self._scroll_to_pack(name)

    def _scroll_to_pack(self, name):
        buf = self.view.get_buffer()
        for i in range(buf.get_line_count() - 1):
            it = buf.get_iter_at_line(i)
            en = it.copy()
            en.forward_to_line_end()
            t = buf.get_text(it, en, False)
            if t[1:2] not in (" ", "+") or t[1:].strip() != "[[Customizations]]":
                continue
            it2 = buf.get_iter_at_line(i + 1)
            en2 = it2.copy()
            en2.forward_to_line_end()
            t2 = buf.get_text(it2, en2, False)
            body = t2[3:] if t2[1:2] in (" ", "+", "-") else t2
            m = re.match(r"\s*listName\s*=\s*[\"']([^\"']+)", body)
            if m and m.group(1) == name:
                # scroll_to_iter leaves an already-visible iter in place; the
                # adjustment is the scroll model, so set it to the span top.
                y, _h = self.view.get_line_yrange(it)
                self.view.get_vadjustment().set_value(y)
                break
        return False

    def _tag(self, buf, name, start, end):
        if end > start:
            buf.apply_tag_by_name(
                name, buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))

    def _tag_content(self, buf, text, off):
        """Syntax tags for one TOML line; offset is its buffer position."""
        if self._in_block:
            close = text.find(self._in_block)
            if close == -1:
                self._tag(buf, "string", off, off + len(text))
                return
            self._tag(buf, "string", off, off + close + 3)
            self._in_block = ""
            self._tag_content(buf, text[close + 3:], off + close + 3)
            return
        stripped = text.lstrip()
        lead = len(text) - len(stripped)
        if not stripped:
            return
        if stripped.startswith("#"):
            self._tag(buf, "comment", off + lead, off + len(text))
            return
        if stripped.startswith("["):
            close = text.find("]", off + lead)
            end = close + 1 if close != -1 else len(text)
            self._tag(buf, "heading", off + lead, off + end)
            return
        m = _KEY.match(text, lead)
        if m:
            self._tag(buf, "key", off + m.start(1), off + m.end(1))
            eq = text.find("=", m.end(1))
            self._tag(buf, "punct", off + eq, off + eq + 1)
            self._tag_value(buf, text, m.end(), off)
            return
        self._tag_scan(buf, text, off)

    def _tag_value(self, buf, text, vs, off):
        # _KEY ends at '=', so the value may start after spaces or a tab
        while vs < len(text) and text[vs] in " \t":
            vs += 1
        value = text[vs:]
        if value.startswith(('"""', "'''")):
            delim = value[:3]
            close = text.find(delim, vs + 3)
            if close == -1:
                self._tag(buf, "string", off + vs, off + vs + 3)
                self._in_block = delim
                self._tag(buf, "string", off + vs + 3, off + len(text))
            else:
                # triple-quoted string closed on its own line
                self._tag(buf, "string", off + vs, off + close + 3)
                self._tag_content(buf, text[close + 3:], off + close + 3)
        elif value.startswith('"'):
            m = _STRING.match(text, vs)
            end = m.end() if m else len(text)
            self._tag(buf, "string", off + vs, off + end)
        elif value.startswith("'"):
            m = _LITERAL.match(text, vs)
            end = m.end() if m else len(text)
            self._tag(buf, "string", off + vs, off + end)
        elif value.startswith("["):
            self._tag_scan(buf, text, off, start=vs)
        # numbers / booleans stay in the theme's plain foreground

    def _tag_scan(self, buf, text, off, start=0):
        for m in _SCAN.finditer(text, start):
            tok = m.group(0)
            if tok.startswith("#"):
                self._tag(buf, "comment", off + m.start(), off + len(text))
                break
            role = "string" if tok[0] in ('"', "'") else "punct"
            self._tag(buf, role, off + m.start(), off + m.end())

    # ---- live restyle ----
    def _restyle(self):
        colors = syn.SCHEMES[self.scheme_name][self._family()]
        buf = self.view.get_buffer()
        table = buf.get_tag_table()
        for role in ("comment", "heading", "key", "string", "punct"):
            table.lookup(role).set_property("foreground", colors[role])
        table.lookup("insert").set_property("foreground", colors["insert"])
        table.lookup("delete").set_property("foreground", colors["delete"])
        # paragraph-background paints the FULL line width, not just the text run
        base = self._base_color()
        table.lookup("insert").set_property(
            "paragraph-background",
            _band(base, colors["insert"], syn.BAND_MIX))
        table.lookup("delete").set_property(
            "paragraph-background",
            _band(base, colors["delete"], syn.BAND_MIX))
        self._gutter_style = {
            "context": colors["comment"],
            "delete": colors["delete"],
            "insert": colors["insert"],
            # The gutter paints theme_bg_color, not theme_base_color: mixing
            # the band from the text base would leave the tint invisible.
            "delete_band": _band(self._gutter_base_color(),
                                 colors["delete"], syn.BAND_MIX),
            "insert_band": _band(self._gutter_base_color(),
                                 colors["insert"], syn.BAND_MIX),
        }
        self._sync_gutter_size()

    # ---- select / theme handlers ----
    def _on_indent(self, combo):
        key = combo.get_active_id()
        if key is None or key == self.indent_key:
            return
        self.indent_key = key
        self.settings.set_toml_preview("indent", key)
        self._regenerate()
        self._render()

    def _on_scheme(self, combo):
        name = combo.get_active_id()
        if name is None or name == self.scheme_name:
            return
        self.scheme_name = name
        self.settings.set_toml_preview("scheme", name)
        self._restyle()

    def _on_theme(self, _settings, _pspec):
        fam = self._family()
        resolved = syn.resolve(self.scheme_name, fam)
        self.scheme_combo.handler_block(self._scheme_handler)
        self.scheme_combo.remove_all()
        self.scheme_name = resolved
        self._fill_schemes()
        self.scheme_combo.handler_unblock(self._scheme_handler)
        if resolved != self.settings.toml_preview()["scheme"]:
            self.settings.set_toml_preview("scheme", resolved)
        self._restyle()

    def _on_destroy(self, _widget):
        settings = gtk_settings()
        if settings is not None and self._theme_handler is not None:
            settings.disconnect(self._theme_handler)
            self._theme_handler = None
