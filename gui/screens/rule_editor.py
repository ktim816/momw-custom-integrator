"""Rule file editor: double-click a rule in the order dialog (brief: editor).

The editor is a page inside the Rule Order window, not a separate dialog:
Close and the window cross return to the rule list (owner 12-17).
GtkSourceView 3 supplies the editor chrome and the mlox.lang highlighting;
suggestions render as a translucent inline ghost line after the cursor
(Copilot-style, owner 12-17), Tab accepts and Ctrl+Tab cycles alternatives.
Data path keys never start absolute: the edited pack's paths start at their
category, another pack's category at the pack name, custom mods at the mod
name (custom/ and custom/umo/ print only on accept); accepting inserts the
full path (owner 12-17). An absolute path already on the line is stripped to
its tail and keeps matching, so appending to a full path still suggests; an
absolute prefix outside the mods dir offers nothing.
Ghosts follow the owning section: entry groups only (data:
[Order]/[NearEnd]/[NearStart]; plugin: those plus [Conflict]/[Requires]/
[Patch]); expression headers keep the outer section, prose groups and lines
outside any section offer nothing (owner 12-17). Data patterns accept the
mlox expansion metacharacters *, ? and <VER> (owner 12-18).
Colours come from the sanctioned syntax_schemes palette
through a generated style scheme (same family logic as the TOML preview).
Shared mlox_base.txt / mlox_user.txt open read only (owner 12-17). Suggestions
are built from the formed caches - the pack baseline, the custom scan cache -
plus the installed packs' first-level category dirs (a shallow disk read,
never a scan); a missing source contributes nothing.
Diagnostics underline the offending span and ride the line's hover tooltip
(owner 12-17: no problems pane, no empty band). Validation is the lightweight
local lint only - no MLOX CLI run (owner 12-17). Saving writes atomically and
returns to the rule list.
"""

import os
import shutil
import tempfile
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkSource", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, Gdk, Gtk, GtkSource, Pango, PangoCairo

from gui.icons import gtk_settings
from gui.widgets import button, dim, hbox, scheme_family, scrolled, spacer
from momw_integrator import baseline as baseline_mod
from momw_integrator import rule_lint, rule_paths
from momw_integrator import syntax_schemes as syn
from momw_integrator.atomic import atomic_write_text
from momw_integrator.state import CustomState
from momw_integrator.theme import C

_LANG_DIR = str(Path(__file__).resolve().parents[1] / "data")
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
    stays outside the prefix.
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
    start = line_start.copy()
    start.set_line_offset(indent)
    return start, stripped, False


class RuleEditPane(Gtk.Box):
    """Editor page hosted by the Rule Order window (owner 12-17)."""

    def __init__(self, app, path, pack, is_data, on_saved=None, on_close=None,
                 on_title=None):
        self.read_only = path.name in rule_paths.SHARED_RULE_NAMES
        title = "%s %s" % (
            "View" if self.read_only else "Edit", path.name
        )
        if pack:
            title += " (%s)" % pack
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(14)
        self.app = app
        self.on_close = on_close
        self.on_title = on_title
        self.path = Path(path)
        self.pack = pack
        self.is_data = is_data
        self.on_saved = on_saved
        self._base_title = title
        self._destroyed = False
        self._lint_src = None
        self._lint = []
        self._theme_handler = None

        if self.read_only:
            hint = ("Shared file - read only. Your rules belong in the pack's "
                    "mlox_my_rules.txt and mlox_*.d.txt.")
        elif is_data:
            hint = ("Data path rules, applied by the app. A translucent ghost "
                    "line continues the typed line with a data path: type a "
                    "pack path from its category, a custom mod from its name, "
                    "or another pack's category from the pack name. An "
                    "absolute path on the line keeps matching from its tail. "
                    "Tab accepts the full path, Ctrl+Tab cycles alternatives. "
                    "Only [Order], [NearEnd] and [NearStart] offer paths; "
                    "[Note] prose and other groups offer nothing. [Order] "
                    "takes full paths and wildcards (*, ?, <VER>), [NearEnd] "
                    "biases matching paths to the end, [NearStart] to the "
                    "start.")
        else:
            hint = ("Plugin load-order rules, applied by the MLOX CLI. A "
                    "translucent ghost line continues the whole typed line "
                    "with a plugin name from the formed caches; Tab accepts "
                    "it, Ctrl+Tab cycles alternatives. Only entry groups "
                    "([Order], [NearEnd], [NearStart], [Conflict], [Requires], "
                    "[Patch]) offer names; [Note] and [Version] prose offers "
                    "nothing. Saving writes the file and returns to the list.")
        self.pack_start(dim(hint, wrap=True), False, False, 0)

        self._collect_candidates()
        if not self.read_only:
            self.pack_start(dim(self._source_note, wrap=True), False, False, 0)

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
        self.pack_start(scrolled(self.view), True, True, 0)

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
        self.pack_start(self.status_note, False, False, 0)

        buf.connect("changed", self._on_changed)
        buf.connect("mark-set", self._on_mark_set)
        self.connect("destroy", self._on_destroy)
        settings = gtk_settings()
        if settings is not None:
            self._theme_handler = settings.connect(
                "notify::gtk-theme-name", self._on_theme)
        row = hbox(8)
        row.pack_start(spacer(), True, True, 0)
        row.pack_start(button("Close", lambda *_: self._try_close(),
                              "Return to the rule list"), False, False, 0)
        if not self.read_only:
            self.save_btn = button(
                "Save", lambda *_: self._save(),
                "Write the file and return to the rule list",
                style="suggested-action")
            row.pack_start(self.save_btn, False, False, 0)
        self.pack_start(row, False, False, 0)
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
        base_lower = {n.lower() for n in base_content}
        plugins = list(base_content) + [
            p for p in custom_plugins if p.lower() not in base_lower
        ]
        base_set = set(base_paths)
        paths = list(base_paths) + [p for p in custom_paths if p not in base_set]
        cats = self._category_dirs() if self.is_data else []
        known = base_set | set(custom_paths)
        paths += [p for p in cats if p not in known]
        self._plugins = plugins
        self._paths = paths
        # (match key, inserted value) pairs. Keys never start absolute: the
        # edited pack's paths start at their category, another pack's category
        # at the pack name, custom mods at the mod name (containers stripped).
        # The value stays the full
        # path, so accepting prints the mods dir prefix. Vanilla Data Files
        # outside the mods dir are not suggested (they would force absolute
        # typing); plugin names match as themselves.
        self._mods_prefix = (self._mods_dir + os.sep) if self._mods_dir else ""
        self._pack_prefix = (
            self._mods_prefix + self.pack + os.sep
            if self._mods_prefix and self.pack else ""
        )
        self._custom_containers = sorted(
            {h.rsplit(os.sep, 1)[0] + os.sep
             for h in (cache.cache.get("mods") or {}) if os.sep in h},
            key=len, reverse=True)
        if self.is_data:
            pairs = []
            for p in paths:
                if self._pack_prefix and p.startswith(self._pack_prefix):
                    pairs.append((p[len(self._pack_prefix):], p))
                elif self._mods_prefix and p.startswith(self._mods_prefix):
                    rel = self._custom_strip(p[len(self._mods_prefix):])
                    pairs.append((rel, p))
            self._candidates = pairs
        else:
            self._candidates = [(p, p) for p in plugins]
        self._entry_sections = (
            rule_lint.DATA_ENTRY_DIRECTIVES
            if self.is_data else rule_lint.ENTRY_DIRECTIVES
        )
        has_b, has_c = bool(base_content or base_paths), bool(
            custom_plugins or custom_paths
        )
        sources = []
        if has_b:
            sources.append("baseline")
        if has_c:
            sources.append("custom cache")
        if cats:
            sources.append("pack categories")
        if sources:
            self._source_note = "Suggestions: " + " + ".join(sources) + "."
        else:
            self._source_note = ("Suggestions off: no baseline or custom cache "
                                 "formed yet.")

    def _custom_strip(self, rel):
        """Drop the custom container prefix (custom/, custom/umo/): keys start
        at the mod name; the container prints only on accept."""
        for cont in self._custom_containers:
            if rel.startswith(cont):
                return rel[len(cont):]
        return rel

    def _category_dirs(self):
        """First-level dirs of every installed pack: the category folders.

        Shallow disk read, never a scan: a missing or unreadable pack dir
        contributes nothing. Categories join the data pool so a whole
        category can be ordered without typing its mod children.
        """
        out = []
        if not self._mods_dir:
            return out
        for m in getattr(self.app, "packs", []) or []:
            if not getattr(m, "installed", False):
                continue
            root = os.path.join(self._mods_dir, m.name)
            try:
                with os.scandir(root) as entries:
                    out.extend(e.path for e in entries if e.is_dir())
            except OSError:
                continue
        return sorted(out)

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
            self._ghost = self._ghost_matches[self._ghost_idx][0]
            view.queue_draw()
            return True
        if not mods and self._ghost:
            buf = view.get_buffer()
            it = buf.get_iter_at_mark(buf.get_insert())
            start, _word, _is_dir = _token_at(it)
            # Replace the typed prefix whole: the candidate keeps its real
            # case and, for a relative data match, gains the mods-dir prefix
            # (owner 12-17).
            candidate = self._ghost_matches[self._ghost_idx][1]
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

    def _section_at(self, it):
        """Lowercase directive of the section owning the cursor line.

        Expression headers ([ANY ...], [DESC /re/ ...]) continue the outer
        section in plugin files; in data files every bracket line resets it,
        since the engine reads only [Order]/[NearEnd]/[NearStart] and [Note]
        is prose.
        """
        buf = self.view.get_buffer()
        section = None
        for i in range(it.get_line() + 1):
            start = buf.get_iter_at_line(i)
            end = start.copy()
            end.forward_to_line_end()
            line = start.get_text(end).split(";", 1)[0].strip()
            if not line.startswith("["):
                continue
            words = line[1:].split(None, 1)
            name = words[0].rstrip("]").lower() if words else ""
            if not self.is_data and name in rule_lint.EXPRESSION_DIRECTIVES:
                continue
            section = name or None
        return section

    def _refresh_ghost(self):
        self._ghost = ""
        self._ghost_matches = []
        self._ghost_idx = 0
        if not self.read_only:
            buf = self.view.get_buffer()
            it = buf.get_iter_at_mark(buf.get_insert())
            typed = self._typed()
            key_typed = typed
            if self.is_data:
                # An absolute path already on the line keeps matching from its
                # tail: strip the pack root (own pack) or the mods dir plus
                # the custom container (rest).
                if self._pack_prefix and typed.startswith(self._pack_prefix):
                    key_typed = typed[len(self._pack_prefix):]
                elif self._mods_prefix and typed.startswith(self._mods_prefix):
                    key_typed = self._custom_strip(
                        typed[len(self._mods_prefix):])
            if key_typed and it.ends_line() and not buf.get_has_selection():
                if typed.startswith("["):
                    pool = [("[%s]" % d, "[%s]" % d) for d in
                            (rule_lint.DATA_DIRECTIVES if self.is_data
                             else rule_lint.PLUGIN_DIRECTIVES)]
                else:
                    pool = (self._candidates
                            if self._section_at(it) in self._entry_sections
                            else [])
                low = key_typed.lower()
                hit = [(k, v) for k, v in pool if k.lower().startswith(low)]
                # Paths under a category come before the bare category dir,
                # so typing a category prefix offers its mods first.
                hit.sort(key=lambda kv: (os.sep not in kv[0], kv[0].lower()))
                self._ghost_matches = [(k[len(key_typed):], v) for k, v in hit]
                if self._ghost_matches:
                    self._ghost = self._ghost_matches[0][0]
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
        if self.on_title is not None:
            self.on_title(self._base_title + (" - unsaved changes" if dirty else ""))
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
        rows = self._lint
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
        rows = [d for d in self._lint if d["line"] == line]
        if not rows:
            return False
        tooltip.set_text("\n".join(
            ("Error: " if d["severity"] == "error" else "Warning: ") + d["message"]
            for d in rows
        ))
        return True

    # ---- save / MLOX check ----
    def _try_close(self):
        if not self.read_only and self._text() != self._initial:
            ask = Gtk.MessageDialog(
                transient_for=self.get_toplevel(), modal=True,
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
        if self.on_close is not None:
            self.on_close()
        else:
            self.destroy()

    def _save(self):
        text = self._text()
        try:
            atomic_write_text(self.path, text)
        except OSError as exc:
            self.app.say("Save failed: %s" % exc)
            return
        self._initial = text
        self._sync_dirty()
        if self.on_saved is not None:
            self.on_saved()
        self.app.refresh_rules_status()
        self.app.say("Saved %s" % self.path.name)
        self._try_close()

    # ---- teardown ----
    def _on_destroy(self, *_args):
        self._destroyed = True
        if self._lint_src is not None:
            GLib.source_remove(self._lint_src)
            self._lint_src = None
        settings = gtk_settings()
        if settings is not None and self._theme_handler is not None:
            settings.disconnect(self._theme_handler)
            self._theme_handler = None
        shutil.rmtree(self._tmp, ignore_errors=True)
