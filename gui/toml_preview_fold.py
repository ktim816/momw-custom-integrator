"""TomlPreview folding mixin: fold regions, marks and the click toggle."""
import re

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from momw_integrator.theme import FOLD_MARK_ALPHA

from gui.toml_preview_util import line_body


class TomlPreviewFold:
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
