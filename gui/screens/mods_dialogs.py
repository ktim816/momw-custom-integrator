"""MergeDialog preview and the rebuild/remove dialogs, split out of mods.py."""

import os
import re
import textwrap
import threading

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, Gtk

from gui.icons import decorate_dialog
from gui.screens.mods_menu import path_at_event
from gui.screens.mods_state import VANILLA_MASTERS
from gui.screens.packs import source_name
from gui.strike import StrikeCellRenderer
from gui.toml_preview import TomlPreview
from gui.widgets import (
    DIALOG_PAD,
    bold,
    button,
    dim,
    fixed_dialog,
    hbox,
    menu_item,
    pack_dialog_body,
    scrolled,
    short_path,
    vbox,
)
from momw_integrator import mlox_sort, relocation, umo_mods
from momw_integrator.text import plural
from momw_integrator.theme import C


def _entry_lines(_column, cell, model, it, _data):
    """Feed the renderer plain lines; the tag decides on the strike."""
    raw = model.get_value(it, 2) or ""
    cell.lines = raw.split("\n")
    cell.strike_first = model.get_value(it, 1) == "REPLACED"
    # Keep the inherited text property in step for anything that reads it.
    cell.set_property("text", raw)


def problems_page(result):
    """Sort errors and warnings as neutral text rows (early-failure fallback).

    Severity is carried by the Error:/Warning: prefix and by the dialog's
    Apply gating, never by text colour (owner 12-15 neutral severity text).
    """
    box = vbox(spacing=6)
    box.set_border_width(10)
    for msg in result.errors:
        box.pack_start(
            Gtk.Label(label="Error: " + msg, wrap=True, xalign=0.0),
            False, False, 0,
        )
    for msg in result.warnings:
        box.pack_start(dim("Warning: " + msg, wrap=True), False, False, 0)
    return scrolled(box)


def _problem_targets(msg):
    """Plugin names quoted in a mlox warning, lower-cased, for row navigation."""
    return [q.lower() for q in re.findall(r'"([^"]+)"', msg)]


def _plain_line(idx):
    """Feed one model column as a single line to a StrikeCellRenderer."""

    def feed(_column, cell, model, it, _data):
        cell.lines = [model.get_value(it, idx) or ""]
        cell.strike_first = False
        cell.set_property("text", cell.lines[0])

    return feed


def _problem_lines(_column, cell, model, it, _data):
    cell.lines = textwrap.wrap(model.get_value(it, 2) or "", 88) or [""]
    cell.strike_first = False
    cell.set_property("text", cell.lines[0])


def _prompt_body(dialog, text):
    """Shared tail of the fixed-footprint prompts: brief-11 footprint, wrapped
    dim body, decoration, show_all, and Cancel as the default response so
    Escape and the window close button never accept."""
    area = fixed_dialog(dialog)
    pack_dialog_body(area, dim(text, wrap=True))
    decorate_dialog(dialog)
    # add_action_widget and the content row are not shown by run(); without
    # show_all the modal opens as an empty title bar (buttons and body hidden).
    dialog.show_all()
    dialog.set_default_response(Gtk.ResponseType.CANCEL)


class RebuildPromptDialog(Gtk.Dialog):
    """After a successful Apply, offer to run Rebuild Config now or postpone."""

    def __init__(self, app, pack):
        super().__init__(
            title="Rebuild Config?", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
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
        later.set_can_default(True)
        run.set_can_default(True)
        self.add_action_widget(later, Gtk.ResponseType.CANCEL)
        self.add_action_widget(run, Gtk.ResponseType.OK)
        # Engine veto (brief 24): the post-Apply prompt is a configurator run too.
        if app.openmw_gate() in ("block", "pending"):
            run.set_sensitive(False)
            run.set_tooltip_text(
                "The %s source requires a newer OpenMW - see step 2."
                % source_name(app)
            )

        # Tight padding keeps the content min-height under the 260 px default;
        # a taller default would be clamped up to the wrapped body's minimum.
        _prompt_body(
            self,
            "Apply rewrote momw-customizations.toml, but openmw.cfg still "
            "describes the previous order. Rebuild Config regenerates "
            "openmw.cfg and the merged plugin for %s with your customizations "
            "applied. This can take several minutes. Later postpones the "
            "rebuild; run Rebuild Config on step 3 when ready." % pack,
        )


class TomlConflictDialog(Gtk.Dialog):
    """Apply guard (brief 65): the TOML changed on disk after the sort ran.

    Applying the preview would overwrite the external edit, so the write is
    refused with a reason: Reload re-runs the sort on the current file,
    Cancel keeps the file untouched. Same fixed footprint as RebuildPromptDialog.
    """

    def __init__(self, app):
        super().__init__(
            title="File changed on disk", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
        cancel = button(
            "Cancel",
            tip="Keep the file as it is now; nothing is written",
            icon="window-close-symbolic",
        )
        reload_btn = button(
            "Reload",
            tip="Re-run the sort on the current file and preview again",
            style="suggested-action",
            icon="view-refresh-symbolic",
        )
        cancel.set_can_default(True)
        reload_btn.set_can_default(True)
        self.add_action_widget(cancel, Gtk.ResponseType.CANCEL)
        self.add_action_widget(reload_btn, Gtk.ResponseType.OK)
        _prompt_body(
            self,
            "momw-customizations.toml was modified after this sort ran. "
            "Apply would overwrite those changes with the preview, so "
            "nothing was written. Reload runs the sort again on the "
            "current file; Cancel keeps the file as it is.",
        )


class UmoRemoveDialog(Gtk.Dialog):
    """Confirm removing whole custom/umo mods through umo (briefs 24/25).

    Same fixed footprint as RebuildPromptDialog. Every target is listed,
    never "and N more"; the body scrolls so a long list cannot inflate the
    window. Cancel is the default response, so Escape or a stray Enter
    never deletes anything. The description is built once at open and never
    changes while the window lives; it states the deletion conditionally
    ("When on, ..."), so an armed switch never reads as a promise about the
    current toggle state. The mod NAMES open from the session cache (raw
    folders until it warms) and overlay when a background query resolves —
    the dialog never waits for umo (brief 01).
    """

    def __init__(self, app, targets):
        super().__init__(
            title="Remove with umo?", transient_for=app.win, modal=True,
            destroy_with_parent=True,
        )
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

        area = fixed_dialog(self)
        self._targets = targets
        self._cache_dir = app.settings["momw_cache_dir"]
        body = dim("", wrap=True)
        body.set_max_width_chars(46)
        # The expanding scroll area stretches the label; its default yalign 0.5
        # would centre the text below the declared content border whenever the
        # text is shorter than the viewport. Pin it to the top like the Rebuild
        # prompt; slack stays above the buttons.
        body.set_valign(Gtk.Align.START)
        body.set_yalign(0.0)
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
        gap.set_size_request(-1, DIALOG_PAD)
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
        """One-shot description; the name list overlays on cache resolution.

        Display by the mod's name (brief 61); the umo remove call and the disk
        deletion still use the folder. The session cache answers at once; a
        cold custom index queries in a worker (brief 01) and repaints the
        names, never blocking the confirmation. An unreadable cache keeps the
        folder names.
        """
        desc = (
            "When on, the mod folder and its downloaded archive go to the "
            "trash after umo removes the mod. Recoverable until the trash "
            "is emptied."
        )
        if not self._cache_dir:
            desc += "\nNo MOMW Cache set: the cached archive stays."
        self.delete_desc.set_text(desc)
        self._refresh_names()
        tools = getattr(self._app, "tools", None)
        binary = tools.get("umo") if tools else None
        if not binary or umo_mods.cached("custom") is not None:
            return
        self._alive = True
        self.connect("destroy", lambda *_: setattr(self, "_alive", False))

        def work():
            try:
                self._app.umo_query(binary, "custom")
            except RuntimeError:
                pass
            GLib.idle_add(done)

        def done():
            if self._alive:
                self._refresh_names()
            return False

        threading.Thread(target=work, daemon=True).start()

    def _refresh_names(self):
        index = umo_mods.cached("custom") or {}
        name_of = {d: e["name"] for d, e in (index.get("by_dir") or {}).items()}
        names = "\n".join(name_of.get(name, name) for name, _path in self._targets)
        self._body.set_text(
            "umo will remove the mods below from the custom modlist.\n"
            "%s\n"
            "openmw.cfg and momw-customizations.toml are not changed; the "
            "config keeps the removed folders until Rebuild Config runs."
            % names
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
        close.set_can_default(True)
        self.add_action_widget(close, Gtk.ResponseType.CANCEL)
        if offer:
            update = button(
                "Update custom mods",
                tip="Run umo install for the custom list, then scan again",
                style="suggested-action",
                icon="view-refresh-symbolic",
            )
            update.set_can_default(True)
            self.add_action_widget(update, Gtk.ResponseType.OK)

        area = fixed_dialog(self)
        body = dim(self._body(kind, detail, offer), wrap=True)
        pack_dialog_body(area, body)
        decorate_dialog(self)
        self.show_all()
        self.set_default_response(Gtk.ResponseType.CANCEL)

    @staticmethod
    def _body(kind, detail, offer):
        lines = "\n".join(detail)
        if kind == "missing":
            if offer:
                return (
                    "These custom mod folders are missing:\n" + lines + "\n"
                    "Update custom mods runs umo install for the custom list "
                    "and creates them. You can also update later from the "
                    "header menu or step 2."
                )
            return (
                "Update custom mods finished, but these folders are still "
                "missing:\n" + lines + "\nCheck the terminal output for why "
                "umo install did not create them."
            )
        if kind == "error":
            if offer:
                return (
                    "The custom mod scan did not complete:\n" + lines + "\n"
                    "Update custom mods runs umo install for the custom list "
                    "and scans again."
                )
            return (
                "Update custom mods finished, but the custom mod scan did not "
                "complete:\n" + lines
            )
        if offer:
            return (
                "No custom mods were found, so Custom Plugins and Custom Mods "
                "are empty. Update custom mods runs umo install for the custom "
                "list and scans again. You can also update later from the "
                "header menu or step 2."
            )
        return (
            "Update custom mods finished and the folders were scanned again, "
            "but no mods were found. Custom Plugins and Custom Mods stay "
            "empty; you can update again later from the header menu or step 2."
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
        self._apply_btn = self.add_button("Apply changes", Gtk.ResponseType.OK)
        self._apply_btn.get_style_context().add_class("suggested-action")

        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(14)
        # Cache indexes for the Entry name overlay (owner 12-13): custom mods
        # and the active pack. The dialog opens on the session cache — raw
        # folder names are the loading state; a cold index resolves in a
        # worker and repaints the rows in place (brief 01: no UI-thread query).
        self._indexes = {
            "custom": umo_mods.cached("custom") or {},
            "pack": umo_mods.cached(app.current_list()) or {},
        }
        self._build_content()
        decorate_dialog(self)
        self.show_all()

    def _build_content(self):
        """(Re)build the result-dependent body; shared by init and mark refresh."""
        area = self.get_content_area()
        result = self.result
        if result.errors:
            self._apply_btn.set_sensitive(False)
            self._apply_btn.set_tooltip_text(
                "Sort failed - nothing to apply; fix the problems and Sort again"
            )
        else:
            self._apply_btn.set_sensitive(True)
            self._apply_btn.set_tooltip_text(
                "Write the insert blocks to momw-customizations.toml, keeping a .bak copy first"
            )
        if result.errors and not result.stats:
            self._show_early_failure(area)
            return
        s = result.stats
        area.pack_start(
            dim(
                "Path blocks: %d, plugin blocks: %d. The insert "
                "section is replaced; your removeData, removeContent, replace and append "
                "entries are preserved. Managed relocation entries (marked # momw:) are "
                "synced to the generated set. Whitespace (array indent, blank lines "
                "before headings) is normalized file-wide. A .bak copy is written first."
                % (s["data_blocks"], s["plugin_blocks"]),
                wrap=True,
            ),
            False,
            False,
            0,
        )
        if result.errors:
            area.pack_start(
                dim(
                    "Sort failed - Apply changes is disabled. The Plugins tab "
                    "shows the unsorted seed order with the error highlighted.",
                    wrap=True,
                ),
                False, False, 0,
            )
        self._summary_note = dim("", wrap=True)
        self._summary_note.set_no_show_all(True)
        area.pack_start(self._summary_note, False, False, 0)

        nb = Gtk.Notebook()
        self._replaces = self.app.replace_map
        off_d, off_p, self._removed, self._inserted = self._off_sources()
        # One membership source for the GENERATED tag (briefs 84/85): the
        # effective overrides the run read (settings + staged marks), carried
        # on the result so the tag matches the order the sort produced.
        self._gen_marks = result.gen_marks
        self._gen_off = result.gen_off
        self._tabs = (
            ("Paths", result.sim_data, result.base_data_raw, off_d, True),
            ("Plugins", result.sim_plugins, result.base_plugins, off_p, False),
        )
        trees, self._stores = self._build_tabs(nb, self._tabs)

        self._repaint(False)

        if not result.errors:
            nb.append_page(TomlPreview(self.app, result), Gtk.Label(label="TOML"))
        problems = [("Error", m) for m in result.errors] + [
            ("Warning", m) for m in result.warnings
        ]
        if problems:
            nb.append_page(
                self._problems_nav(nb, trees, problems), Gtk.Label(label="Problems")
            )
            nb.set_current_page(nb.get_n_pages() - 1)
        area.pack_start(nb, True, True, 0)
        self.notebook = nb
        self._start_name_resolution(
            getattr(self.app, "tools", None), self.app.current_list())

    def _refresh(self, result):
        """A generated-mark toggle re-ran the sort: rebuild, never overlay.

        The marks change the order and the row count, so the fixed-order
        in-place overlay (_repaint(True)) does not apply; the body is rebuilt
        from the fresh result (brief 84).
        """
        self.result = result
        area = self.get_content_area()
        for child in area.get_children():
            area.remove(child)
            child.destroy()
        self._build_content()
        self.show_all()

    def _show_early_failure(self, area):
        """Early failure: no lists were read, nothing to show but the reason."""
        area.pack_start(
            dim(
                "Sort failed - no order was produced, so there is nothing to "
                "apply. The problems are listed on the Problems tab.",
                wrap=True,
            ),
            False, False, 0,
        )
        nb = Gtk.Notebook()
        nb.append_page(problems_page(self.result), Gtk.Label(label="Problems"))
        area.pack_start(nb, True, True, 0)
        self.notebook = nb

    def _off_sources(self):
        """OFF labeling sources: tracked custom lists plus the TOML second source."""
        cl = self.app.custom_lists
        off_d = {p for p in cl.all(True) if not cl.enabled(True, p)}
        off_p = {p for p in cl.all(False) if not cl.enabled(False, p)}
        # A base entry switched off by removeData/removeContent is not in the
        # tracked custom lists, so the TOML is read here as the second source.
        # Managed relocation entries (brief 85) are excluded: a relocated
        # plugin is active at the tail, never OFF.
        removed = relocation.owner_removed(
            self.app.settings["customizations"], self.app.current_list()
        )
        # A relocated [NearEnd] entry is written into removeData/removeContent AND
        # re-inserted at the tail, so it is active, not OFF. Anything the insert
        # groups add back is excluded from the disabled labeling.
        inserted = set()
        for items in self.result.grouped_data.values():
            inserted.update(items)
        for items in self.result.grouped_plugins.values():
            inserted.update(items)
        return off_d, off_p, removed, inserted

    def _build_tabs(self, nb, tabs):
        """Paths/Plugins tables: StrikeCellRenderer in every column, SINGLE row."""
        trees = {}
        stores = {}
        for title, _sim, _base, _off, is_path in tabs:
            store = Gtk.ListStore(str, str, str, str, str, str)
            tree = Gtk.TreeView(model=store)
            trees[title] = tree
            tree.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
            # Column 5 carries the GENERATED provenance tooltip (brief 84);
            # other rows leave it empty, so they show no tooltip.
            tree.set_tooltip_column(5)
            if not is_path:
                tree.connect("button-press-event", self._plugins_click)
            # Every column paints its own state band (StrikeCellRenderer), so
            # hover and the coloured selection cover the WHOLE row, as on step 3.
            ir = StrikeCellRenderer()
            ir.right = True
            ic = Gtk.TreeViewColumn("#", ir, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            ic.set_cell_data_func(ir, _plain_line(0))
            ic.set_min_width(56)
            # Owner decision (brief 43): the # HEADER sits right, level with the
            # right-aligned numbers; cell alignment is untouched.
            ic.set_alignment(1.0)
            tree.append_column(ic)
            tr = StrikeCellRenderer()
            tc = Gtk.TreeViewColumn("Tag", tr, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            tc.set_cell_data_func(tr, _plain_line(1))
            tc.set_min_width(96)
            tree.append_column(tc)
            nr = StrikeCellRenderer()
            nc = Gtk.TreeViewColumn("Entry", nr, foreground=3, background=4)  # pyright: ignore[reportCallIssue]
            nc.set_cell_data_func(nr, _entry_lines)
            nc.set_expand(True)
            nc.set_resizable(True)
            tree.append_column(nc)

            stores[title] = store
            nb.append_page(scrolled(tree), Gtk.Label(label=title))
        return trees, stores

    def _plugins_click(self, tree, event):
        """Right-click a Plugins row: toggle its GENERATED mark (brief 84)."""
        if event.button != 3:
            return False
        found = path_at_event(tree, event)
        if not found:
            return False
        path = found[0]
        sel = tree.get_selection()
        if not sel.path_is_selected(path):
            sel.unselect_all()
            sel.select_path(path)
        model = tree.get_model()
        it = model.get_iter(path)
        # Rows number the sim list 1:1; a REPLACED Entry cell holds two lines,
        # so the raw name comes from the result, not the display text.
        n = int(model.get_value(it, 0)) - 1
        if not 0 <= n < len(self.result.sim_plugins):
            return False
        name = self.result.sim_plugins[n]
        # Brief 85: the mark menu rides base, non-locked rows only; a custom
        # insert keeps the brief-84 sort-tail behavior with no relocation.
        base_set = {b.lower() for b in self.result.base_plugins}
        if name.lower() not in base_set or name.lower() in VANILLA_MASTERS:
            return False
        generated = mlox_sort.is_pinned_tail(
            name, self._gen_marks, self._gen_off)
        # Variant B (brief 85): a disable outranks a GENERATED mark. An OFF row
        # (owner disable on disk or staged) cannot be marked; Unmark stays
        # available to clear a dormant mark.
        disabled = (
            self._removed.plugin_hit(name)
            or self.app.pending_edits()._staged_disable(name)
        )
        if generated:
            label, tip, sensitive = (
                "Unmark generated",
                "Return this artifact to the normal MLOX sort",
                True,
            )
        elif disabled:
            label, tip, sensitive = (
                "Mark as generated",
                "Disabled plugins cannot be marked generated",
                False,
            )
        else:
            label, tip, sensitive = (
                "Mark as generated",
                "Pin this plugin to the generated tail, out of the MLOX sort",
                True,
            )
        menu = Gtk.Menu()
        menu.append(menu_item(
            label, lambda *_: self._toggle_generated(name), tip=tip,
            sensitive=sensitive))
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _toggle_generated(self, name):
        """Stage the mark and refresh the dry run (the order changes).

        Brief 85: the toggle stages in Pending like a checkbox disable;
        settings and the TOML stay untouched until Apply. The fresh dry run
        reads the staged membership, so Apply stays blocked until it lands.
        """
        generated = mlox_sort.is_pinned_tail(
            name, self._gen_marks, self._gen_off)
        persisted = mlox_sort.is_pinned_tail(
            name, self.app.settings.generative_plugins(),
            self.app.settings.generative_off())
        self.app.pending_edits().stage_generated(name, not generated, persisted)
        self._apply_btn.set_sensitive(False)
        self._apply_btn.set_tooltip_text(
            "Refreshing the dry run after the mark change...")
        self.app.run_sort_async(self._refresh)

    def _display(self, value, is_path):
        """Entry name overlay: cached mod names replace raw folder components."""
        if not is_path:
            return value
        text = short_path(value, self.app.root_dir)
        # INSERT already says this is a custom mod, so the marker prefix
        # carries no information here and only eats column width.
        marker = "custom/umo/"
        custom = text.startswith(marker)
        if custom:
            text = text[len(marker) :]
        # Same display names as the step-3 tables (owner 12-13): the
        # cache mod name and the download_info child file_name replace
        # the raw folder components, and the base category level is
        # dropped (step 3 never shows it). The TOML tab stays verbatim.
        parts = text.split("/")
        idx = self._indexes["custom" if custom else "pack"]
        if not custom:
            by_dir = idx.get("by_dir") or {}
            # A leading component that is not a cached mod folder is the
            # category; drop it. A mod directly under the root keeps it.
            if len(parts) > 1 and parts[0] not in by_dir:
                parts = parts[1:]
        return "/".join(umo_mods.display_parts(parts, 0, idx))

    def _rows_for(self, sim, base, off, is_path):
        """Classify each sim entry: OFF / REPLACED / GENERATED / BASE / INSERT."""
        base_set = set(base)
        insert_bg = C["row_ok"]
        rows = []
        off_total = replaced_total = 0
        n = 0
        for item in sim:
            n += 1
            shown = self._display(item, is_path)
            tip = ""
            if is_path:
                rel = (
                    os.path.relpath(item, self.app.root_dir)
                    if self.app.root_dir else item
                )
                hit = (
                    self._removed.data_hit(item)
                    or self._removed.data_hit(shown)
                    or self._removed.data_hit(rel)
                )
            else:
                hit = self._removed.plugin_hit(item)
            if item in off:
                tag, fg, bg = "OFF", C["bad"], C["row_bad"]
                entry = shown
                off_total += 1
            elif item in self._replaces:
                tag, fg, bg = "REPLACED", C["info"], C["row_info"]
                other = self._replaces[item]
                if isinstance(other, (list, tuple, set)):
                    others = [self._display(o, is_path) for o in other]
                else:
                    others = [self._display(other, is_path)]
                # The map may be keyed either way round; whichever side is a
                # base path is the original that gets struck through.
                if item in base_set:
                    old_lines, new_line = [shown], "  ".join(others)
                else:
                    old_lines, new_line = others, shown
                entry = "%s\n%s" % ("  ".join(old_lines), new_line)
                replaced_total += 1
            elif hit and item in base_set and item not in self._inserted:
                tag, fg, bg = "OFF", C["bad"], C["row_bad"]
                entry = shown
                off_total += 1
            elif not is_path and mlox_sort.is_pinned_tail(
                    item, self._gen_marks, self._gen_off):
                # GENERATED overrides BASE/INSERT; OFF/REPLACED above still win.
                tag, fg, bg = "GENERATED", C["warn"], C["row_warn"]
                entry = shown
                source = mlox_sort.generated_source(
                    item, self._gen_marks, self._gen_off)
                tip = (
                    "Generated artifact: manual mark"
                    if source == "manual"
                    else "Generated artifact: built-in default"
                )
            elif item in base_set:
                tag, fg, bg = "BASE", None, None
                entry = shown
            else:
                tag, fg, bg = "INSERT", C["ok"], insert_bg
                entry = shown
            rows.append([str(n), tag, entry, fg, bg, tip])
        return rows, off_total, replaced_total

    def _repaint(self, update):
        """Fill the tables, or update them in place once names resolve.

        Row order and count never change (the sim lists are fixed), so an
        overlay keeps the selection and scroll position.
        """
        off_total = replaced_total = 0
        for title, sim, base, off, is_path in self._tabs:
            rows, o, r = self._rows_for(sim, base, off, is_path)
            off_total += o
            replaced_total += r
            store = self._stores[title]
            if not update:
                for row in rows:
                    store.append(row)
                continue
            it = store.get_iter_first()
            for row in rows:
                for col, value in enumerate(row):
                    store.set_value(it, col, value)
                it = store.iter_next(it)
        notes = []
        if off_total:
            notes.append(
                plural(off_total, "entry", "entries") + " marked OFF: switched "
                "off in the tracked custom lists or by removeData/removeContent "
                "in the customization file, so momw-configurator leaves them "
                "out of the config."
            )
        if replaced_total:
            notes.append(
                "REPLACED rows: %d. The original path is struck through above "
                "the path that takes its place." % replaced_total
            )
        if notes:
            self._summary_note.set_text(" ".join(notes))
            self._summary_note.show()
        else:
            self._summary_note.hide()

    def _start_name_resolution(self, tools, pack_name):
        """Cold indexes resolve off the UI thread (brief 01); the observer leg
        (app.umo_query) carries the request note on the statusbar/header."""
        if getattr(self, "_names_started", False):
            return
        self._names_started = True
        self._alive = True
        self.connect("destroy", lambda *_: setattr(self, "_alive", False))
        binary = tools.get("umo") if tools else None
        if binary:
            for slot, pack in (("custom", "custom"), ("pack", pack_name)):
                if umo_mods.cached(pack) is None:
                    self._resolve_names(slot, pack, binary)

    def _resolve_names(self, slot, pack, binary):
        """Warm one pack index in a worker; repaint the tables on resolution.

        A failed query keeps the raw folder names (the previous behavior of a
        failed synchronous read); a destroyed dialog ignores the answer.
        """
        def work():
            try:
                self.app.umo_query(binary, pack)
            except RuntimeError:
                pass
            GLib.idle_add(done)

        def done():
            if self._alive:
                idx = umo_mods.cached(pack)
                if idx is not None:
                    self._indexes[slot] = idx
                    self._repaint(True)
            return False

        threading.Thread(target=work, daemon=True).start()

    def _problems_nav(self, nb, trees, problems):
        """Problems tab as a navigator: activating a row jumps to the row it names.

        Errors target the Plugins tab (the sort failure); a warning targets the
        first plugin it quotes (Plugins), falling back to Paths for a data-path
        warning and to Plugins when nothing is named. Same table shape and
        theme warn/error colours as the Paths/Plugins tabs (owner 12-16).
        """
        store = Gtk.ListStore(str, str, str, int, str, str, str)
        tree = Gtk.TreeView(model=store)
        tree.get_selection().set_mode(Gtk.SelectionMode.SINGLE)
        ir = StrikeCellRenderer()
        ir.right = True
        ic = Gtk.TreeViewColumn("#", ir, foreground=4, background=5)  # pyright: ignore[reportCallIssue]
        ic.set_cell_data_func(ir, _plain_line(0))
        ic.set_min_width(56)
        ic.set_alignment(1.0)
        tree.append_column(ic)
        sr = StrikeCellRenderer()
        sc = Gtk.TreeViewColumn("Severity", sr, foreground=4, background=5)  # pyright: ignore[reportCallIssue]
        sc.set_cell_data_func(sr, _plain_line(1))
        sc.set_min_width(96)
        tree.append_column(sc)
        mr = StrikeCellRenderer()
        mc = Gtk.TreeViewColumn("Problem", mr, foreground=4, background=5)  # pyright: ignore[reportCallIssue]
        mc.set_cell_data_func(mr, _problem_lines)
        mc.set_expand(True)
        tree.append_column(mc)
        sim_lower = {v.lower() for v in self.result.sim_plugins}
        for n, (sev, msg) in enumerate(problems, 1):
            targets = _problem_targets(msg)
            page, key = 1, None
            if sev == "Warning" and not targets:
                page = 0  # data-path cycle names no plugin
            for t in targets:
                if t in sim_lower:
                    page, key = 1, t
                    break
            fg = C["bad"] if sev == "Error" else C["warn"]
            bg = C["row_bad"] if sev == "Error" else C["row_warn"]
            store.append([str(n), sev.upper(), msg, page, fg, bg, key or ""])

        def activate(tv, path, _col):
            it = store.get_iter(path)
            page = store.get_value(it, 3)
            key = store.get_value(it, 6)
            nb.set_current_page(page)
            target = trees["Plugins" if page == 1 else "Paths"]
            if key:
                model = target.get_model()
                row = model.get_iter_first()
                while row is not None:
                    if (model.get_value(row, 2) or "").lower() == key:
                        p = model.get_path(row)
                        target.scroll_to_cell(p, None, True, 0.5, 0.0)
                        target.set_cursor(p, None, False)
                        target.get_selection().select_path(p)
                        break
                    row = model.iter_next(row)

        tree.connect("row-activated", activate)
        return scrolled(tree)
