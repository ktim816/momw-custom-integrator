"""Rule file editor: double-click a rule in the order dialog (brief: editor).

GtkSourceView 3 supplies the editor chrome and the mlox.lang highlighting;
suggestions render as a translucent inline ghost line after the cursor
(Copilot-style, owner 12-17), Tab accepts and Ctrl+Tab cycles alternatives.
Colours come from the sanctioned syntax_schemes palette
through a generated style scheme (same family logic as the TOML preview).
Shared mlox_base.txt / mlox_user.txt open read only (owner 12-17). Suggestions
are built ONLY from formed caches - the pack baseline, the custom scan cache,
or both; a missing source contributes nothing and never triggers a scan.
Diagnostics underline the offending span and ride the line's hover tooltip
(owner 12-17: no problems pane, no empty band). Saving writes atomically and,
for plugin files, runs the MLOX CLI check on a worker thread; its messages
join the same underlines and tooltips.
"""

import shutil
import tempfile
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkSource", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, Gdk, Gtk, GtkSource, Pango, PangoCairo

from gui.icons import decorate_dialog, gtk_settings
from gui.widgets import dim, scheme_family, scrolled
from momw_integrator import baseline as baseline_mod
from momw_integrator import rule_check, rule_lint, rule_paths
from momw_integrator import syntax_schemes as syn
from momw_integrator.state import CustomState
from momw_integrator.theme import C

_LANG_DIR = str(Path(__file__).resolve().parents[1] / "data")
_PLUGIN_DIRECTIVES = (
    "Order", "NearEnd", "NearStart", "Conflict", "Requires", "Patch",
    "Note", "Version", "ALL", "ANY", "NOT", "DESC", "VER", "SIZE", "Official",
)
_DATA_DIRECTIVES = ("Order", "NearEnd")
# lang style -> palette role; directives carry bold for scanability.
_STYLE_ROLES = {
    "comment": "comment", "section": "heading", "directive": "heading",
    "plugin": "key", "path": "string",
}
_BOLD_STYLES = {"directive"}


def _scheme_xml(name, fam):
    colors = syn.SCHEMES[name][fam]
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<style-scheme id="momw-rules" _name="MOMW rules" version="1.0">',
        '  <style name="text" foreground="%s"/>' % colors["punct"],
    ]
    for style, role in _STYLE_ROLES.items():
        bold = ' bold="true"' if style in _BOLD_STYLES else ""
        out.append('  <style name="mlox:%s" foreground="%s"%s/>'
                   % (style, colors[role], bold))
    out.append("</style-scheme>")
    return "\n".join(out)


_LANG_MANAGER = None


def _mlox_language():
    # A private manager: set_search_path asserts the manager has not loaded
    # language ids yet, and the default one is already used by the TOML preview.
    # The system dirs stay on the path: the RelaxNG schema lives there.
    global _LANG_MANAGER
    if _LANG_MANAGER is None:
        _LANG_MANAGER = GtkSource.LanguageManager()
        _LANG_MANAGER.set_search_path(
            [_LANG_DIR] + GtkSource.LanguageManager.get_default().get_search_path())
    return _LANG_MANAGER.get_language("mlox")


def _load_scheme(tmp_dir):
    sm = GtkSource.StyleSchemeManager()
    sm.set_search_path(
        [tmp_dir] + GtkSource.StyleSchemeManager.get_default().get_search_path())
    return sm.get_scheme("momw-rules")


def _token_at(iter):
    """(prefix start iter, typed text, directive mode) at the cursor.

    The prefix is the whole line so far, not the last word: multi-word
    plugin names keep matching after a space (owner 12-17). Leading indent
    and a data= marker stay outside the prefix.
    """
    line_start = iter.copy()
    line_start.set_line_offset(0)
    line = line_start.get_text(iter)
    stripped = line.lstrip()
    indent = len(line) - len(stripped)
    if stripped.startswith("["):
        bracket = line_start.copy()
        bracket.set_line_offset(indent)
        return bracket, line[indent + 1:], True
    if stripped.startswith("data="):
        indent += len("data=")
        stripped = stripped[len("data="):]
    start = line_start.copy()
    start.set_line_offset(indent)
    return start, stripped, False


class RuleEditDialog(Gtk.Dialog):
    def __init__(self, app, path, pack, is_data, on_saved=None, parent=None):
        self.read_only = path.name in rule_paths.SHARED_RULE_NAMES
        title = "%s %s" % (
            "View" if self.read_only else "Edit", path.name
        )
        if pack:
            title += " (%s)" % pack
        super().__init__(title=title, transient_for=parent or app.win, modal=True,
                         destroy_with_parent=True)
        self.app = app
        self.path = Path(path)
        self.pack = pack
        self.is_data = is_data
        self.on_saved = on_saved
        self._base_title = title
        self._gen = 0
        self._destroyed = False
        self._checking = False
        self._lint_src = None
        self._lint = []
        self._mlox = []
        self._theme_handler = None

        self.set_default_size(760, 560)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        if not self.read_only:
            save = self.add_button("Save", Gtk.ResponseType.OK)
            save.get_style_context().add_class("suggested-action")
            save.set_tooltip_text(
                "Write the file; plugin rules are then checked by the MLOX CLI"
            )
            self.save_btn = save

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        if self.read_only:
            hint = ("Shared file - read only. Your rules belong in the pack's "
                    "mlox_my_rules.txt and mlox_*.d.txt.")
        elif is_data:
            hint = ("Data path rules, applied by the app. A translucent ghost "
                    "line continues the whole typed line with a data path "
                    "from the formed caches; Tab accepts it, Ctrl+Tab cycles "
                    "alternatives. [Order] takes full paths and wildcards, "
                    "[NearEnd] biases matching paths to the end.")
        else:
            hint = ("Plugin load-order rules, applied by the MLOX CLI. A "
                    "translucent ghost line continues the whole typed line "
                    "with a plugin name from the formed caches; Tab accepts "
                    "it, Ctrl+Tab cycles alternatives. Saving runs the MLOX "
                    "check automatically.")
        area.pack_start(dim(hint, wrap=True), False, False, 0)

        self._collect_candidates()
        if not self.read_only:
            area.pack_start(dim(self._source_note, wrap=True), False, False, 0)

        self.view = GtkSource.View()
        self.view.set_monospace(True)
        self.view.set_show_line_numbers(True)
        self.view.set_tab_width(4)
        self.view.set_auto_indent(True)
        self.view.set_editable(not self.read_only)
        if self.read_only:
            self.view.set_cursor_visible(False)
        self.view.set_top_margin(6)
        self.view.set_has_tooltip(True)
        self.view.connect("query-tooltip", self._on_tooltip)
        area.pack_start(scrolled(self.view), True, True, 0)

        buf = self.view.get_buffer()
        self._tmp = tempfile.mkdtemp(prefix="momw-rules-")
        self._install_highlight()
        self._initial = self.path.read_text(encoding="utf-8", errors="replace")
        buf.set_text(self._initial)
        buf.create_tag("lint-error", underline=Pango.Underline.ERROR,
                       underline_rgba=self._rgba(C["bad"]))
        buf.create_tag("lint-warn", underline=Pango.Underline.ERROR,
                       underline_rgba=self._rgba(C["warn"]))

        self._ghost = ""
        self._ghost_matches = []
        self._ghost_idx = 0
        if not self.read_only:
            self.view.connect("key-press-event", self._tab_key)
            self.view.connect_after("draw", self._draw_ghost)

        self.status_note = dim("")
        self.status_note.set_no_show_all(True)
        area.pack_start(self.status_note, False, False, 0)

        buf.connect("changed", self._on_changed)
        buf.connect("mark-set", self._on_mark_set)
        self.connect("response", self._on_response)
        self.connect("destroy", self._on_destroy)
        settings = gtk_settings()
        if settings is not None:
            self._theme_handler = settings.connect(
                "notify::gtk-theme-name", self._on_theme)
        decorate_dialog(self)
        self.show_all()
        self._sync_dirty()
        if not self.read_only:
            GLib.idle_add(self._run_lint)

    # ---- caches / suggestions ----
    def _collect_candidates(self):
        self._mods_dir = self.app.settings["mods_dir"] or ""
        base = baseline_mod.load(self.pack) if self.pack else None
        base_paths, base_content = (
            baseline_mod.base_lists(base, self._mods_dir) if base else ([], [])
        )
        cache = CustomState()
        custom_paths = sorted(cache.known[True])
        custom_plugins = sorted(cache.known[False])
        self._base_plugins = list(base_content)
        self._custom_plugins = custom_plugins
        base_lower = {n.lower() for n in base_content}
        plugins = list(base_content) + [
            p for p in custom_plugins if p.lower() not in base_lower
        ]
        base_set = set(base_paths)
        paths = list(base_paths) + [p for p in custom_paths if p not in base_set]
        self._plugins = plugins
        self._paths = paths
        self._candidates = paths if self.is_data else plugins
        has_b, has_c = bool(base_content or base_paths), bool(
            custom_plugins or custom_paths
        )
        if has_b and has_c:
            self._source_note = "Suggestions: baseline + custom cache."
        elif has_b:
            self._source_note = "Suggestions: baseline only (custom cache not formed)."
        elif has_c:
            self._source_note = "Suggestions: custom cache only (no baseline)."
        else:
            self._source_note = ("Suggestions off: no baseline or custom cache "
                                 "formed yet.")

    # ---- highlighting ----
    def _write_scheme(self):
        scheme_name = syn.resolve(
            self.app.settings.toml_preview()["scheme"], scheme_family())
        Path(self._tmp, "momw-rules.xml").write_text(
            _scheme_xml(scheme_name, scheme_family()), encoding="utf-8")
        return _load_scheme(self._tmp)

    def _install_highlight(self):
        buf = self.view.get_buffer()
        buf.set_language(_mlox_language())
        buf.set_style_scheme(self._write_scheme())
        buf.set_highlight_syntax(True)

    def _on_theme(self, *_args):
        self.view.get_buffer().set_style_scheme(self._write_scheme())

    @staticmethod
    def _rgba(spec):
        out = Gdk.RGBA()
        out.parse(spec)
        return out

    # ---- editing / lint ----
    def _text(self):
        buf = self.view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def _tab_key(self, view, event):
        if event.keyval not in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab):
            return False
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if mods == Gdk.ModifierType.CONTROL_MASK and self._ghost_matches:
            self._ghost_idx = (self._ghost_idx + 1) % len(self._ghost_matches)
            self._ghost = self._ghost_matches[self._ghost_idx][len(self._typed()):]
            view.queue_draw()
            return True
        if not mods and self._ghost:
            buf = view.get_buffer()
            it = buf.get_iter_at_mark(buf.get_insert())
            start, _word, _is_dir = _token_at(it)
            # Replace the typed prefix whole: the candidate keeps its real
            # case even when the owner typed lower/upper (owner 12-17).
            candidate = self._ghost_matches[self._ghost_idx]
            buf.begin_user_action()
            buf.delete(start, it)
            buf.insert(it, candidate)
            buf.end_user_action()
        return True

    def _typed(self):
        buf = self.view.get_buffer()
        it = buf.get_iter_at_mark(buf.get_insert())
        _start, word, is_dir = _token_at(it)
        return ("[" + word) if is_dir else word

    def _on_mark_set(self, buf, _it, mark):
        if mark == buf.get_insert():
            self._refresh_ghost()

    def _refresh_ghost(self):
        self._ghost = ""
        self._ghost_matches = []
        self._ghost_idx = 0
        if not self.read_only:
            buf = self.view.get_buffer()
            it = buf.get_iter_at_mark(buf.get_insert())
            typed = self._typed()
            if typed and it.ends_line() and not buf.get_has_selection():
                pool = (
                    ["[%s]" % d for d in
                     (_DATA_DIRECTIVES if self.is_data else _PLUGIN_DIRECTIVES)]
                    if typed.startswith("[") else self._candidates
                )
                low = typed.lower()
                self._ghost_matches = sorted(
                    (c for c in pool if c.lower().startswith(low)), key=str.lower
                )
                if self._ghost_matches:
                    self._ghost = self._ghost_matches[0][len(typed):]
        self.view.queue_draw()

    def _draw_ghost(self, view, cr):
        if not self._ghost:
            return
        buf = view.get_buffer()
        if buf.get_has_selection():
            return
        it = buf.get_iter_at_mark(buf.get_insert())
        if not it.ends_line():
            return
        rect = view.get_iter_location(it)
        # The draw signal's cairo context is in WIDGET coordinates (gutter
        # included); converting to the TEXT window would shift the ghost left
        # by the gutter width (owner 12-17).
        x, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, rect.x, rect.y)
        layout = view.create_pango_layout(self._ghost)
        layout.set_font_description(
            view.get_style_context().get_font(Gtk.StateFlags.NORMAL))
        rgba = self._rgba(C["muted"])
        rgba.alpha = 0.55
        cr.save()
        Gdk.cairo_set_source_rgba(cr, rgba)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        cr.restore()

    def _on_changed(self, *_args):
        self._mlox = []
        self._sync_dirty()
        self._update_status()
        self._refresh_ghost()
        if self._lint_src is not None:
            GLib.source_remove(self._lint_src)
        self._lint_src = GLib.timeout_add(300, self._run_lint)

    def _sync_dirty(self):
        if self.read_only:
            return
        dirty = self._text() != self._initial
        self.set_title(self._base_title + (" - unsaved changes" if dirty else ""))
        self.save_btn.set_sensitive(dirty)

    def _run_lint(self):
        self._lint_src = None
        if self._destroyed:
            return False
        self._lint = rule_lint.lint(
            self._text(), self.is_data,
            self._plugins or None, self._paths or None,
        )
        self._paint_lint()
        self._update_status()
        return False

    def _paint_lint(self):
        buf = self.view.get_buffer()
        start, end = buf.get_bounds()
        for tag in ("lint-error", "lint-warn"):
            buf.remove_tag_by_name(tag, start, end)
        for d in self._lint:
            if d["line"] >= buf.get_line_count():
                continue
            it = buf.get_iter_at_line_offset(d["line"], d["col"])
            en = it.copy()
            if d["end"] > d["col"]:
                en.set_line_offset(min(d["end"], it.get_chars_in_line()))
            else:
                en.forward_to_line_end()
            buf.apply_tag_by_name(
                "lint-error" if d["severity"] == "error" else "lint-warn", it, en
            )

    def _update_status(self):
        rows = self._lint + self._mlox
        if rows:
            errors = sum(1 for d in rows if d["severity"] == "error")
            self.status_note.set_text(
                "%d error(s), %d warning(s) - hover the underlined lines"
                % (errors, len(rows) - errors)
            )
            self.status_note.show()
        else:
            self.status_note.hide()

    def _on_tooltip(self, view, x, y, keyboard, tooltip):
        buf = view.get_buffer()
        if keyboard:
            it = buf.get_iter_at_mark(buf.get_insert())
        else:
            bx, by = view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
            ok, it = view.get_iter_at_location(bx, by)
            if not ok:
                return False
        line = it.get_line()
        rows = [d for d in self._lint + self._mlox if d["line"] == line]
        if not rows:
            return False
        tooltip.set_text("\n".join(
            ("Error: " if d["severity"] == "error" else "Warning: ") + d["message"]
            for d in rows
        ))
        return True

    # ---- save / MLOX check ----
    def _on_response(self, _dlg, response):
        if response == Gtk.ResponseType.OK:
            self._save()
        elif response in (Gtk.ResponseType.CLOSE, Gtk.ResponseType.DELETE_EVENT):
            self._try_close()

    def _try_close(self):
        if not self.read_only and self._text() != self._initial:
            ask = Gtk.MessageDialog(
                transient_for=self, modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.NONE,
                text="Discard unsaved changes to %s?" % self.path.name,
            )
            ask.add_button("Keep editing", Gtk.ResponseType.CANCEL)
            discard = ask.add_button("Discard", Gtk.ResponseType.OK)
            discard.get_style_context().add_class("destructive-action")
            answer = ask.run()
            ask.destroy()
            if answer != Gtk.ResponseType.OK:
                return
        self.destroy()

    def _save(self):
        text = self._text()
        tmp = Path(str(self.path) + ".tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            self.app.say("Save failed: %s" % exc)
            return
        self._initial = text
        self._sync_dirty()
        if self.on_saved is not None:
            self.on_saved()
        self.app.refresh_rules_status()
        if self.is_data:
            self.app.say("Saved %s" % self.path.name)
            return
        self._start_check(text)

    def _start_check(self, text):
        self._gen += 1
        gen = self._gen
        self._checking = True
        self.app.busy(True, owner="rule-check")
        noted = self.app.flag_note_free()
        if noted:
            self.app._job_note("Checking rules with MLOX...", None)
        base_plugins, custom_plugins = self._base_plugins, self._custom_plugins

        def work():
            diags, summary = rule_check.run_check(
                self.pack, text, base_plugins, custom_plugins
            )
            GLib.idle_add(self._check_done, gen, diags, summary, noted)

        threading.Thread(target=work, daemon=True).start()

    def _check_done(self, gen, diags, summary, noted):
        if self._destroyed or gen != self._gen:
            return False
        self._checking = False
        self.app.busy(False, owner="rule-check")
        self._mlox = diags
        self._paint_lint()
        self._update_status()
        self.app.say(summary)
        if noted:
            self.app._finish_progress(summary)
        return False

    # ---- teardown ----
    def _on_destroy(self, *_args):
        self._destroyed = True
        self._gen += 1
        if self._lint_src is not None:
            GLib.source_remove(self._lint_src)
            self._lint_src = None
        if self._checking:
            self.app.busy(False, owner="rule-check")
        settings = gtk_settings()
        if settings is not None and self._theme_handler is not None:
            settings.disconnect(self._theme_handler)
            self._theme_handler = None
        shutil.rmtree(self._tmp, ignore_errors=True)
