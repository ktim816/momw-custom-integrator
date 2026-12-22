"""ModsScreen actions mixin: row clicks, context menu, clipboard/browser, sort."""
from functools import partial
import os
from pathlib import Path
import subprocess
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gdk, Gio, Gtk

from gui.app_status import BUSY_MSG
from gui.screens.mods_dialogs import MergeDialog
from gui.screens.mods_dialogs import RebuildPromptDialog
from gui.screens.mods_dialogs import TomlConflictDialog
from gui.screens.mods_state import T_HEADER

from momw_integrator import mlox_sort
from momw_integrator import sandbox
from momw_integrator import umo_mods
from momw_integrator.toml_edit import commit_toml

from gui.screens.mods_menu import _menu_item, _popup_menu, path_at_event


class ModsActions:
    def _click(self, tree, event, key):
        if event.button == 1:
            return self._fold_click(tree, event, key)
        if event.button != 3:
            return False
        found = path_at_event(tree, event)
        sel = tree.get_selection()
        row = None
        if found:
            if not sel.path_is_selected(found[0]):
                sel.unselect_all()
                sel.select_path(found[0])
            row = self._row(key, tree.get_model().get_iter(found[0]))
        rows = self._selected(key) or ([row] if row else [])
        menu = Gtk.Menu()
        item = partial(_menu_item, menu)

        if rows:
            suffix = " (%d)" % len(rows) if len(rows) > 1 else ""
            # A running job owns the disk/state: mutation items carry the busy
            # reason in their tooltip, view-only items stay available.
            busy = self.app.is_busy()
            busy_tip = BUSY_MSG
            can_enable = any(not self._row_enabled(r) for r in rows)
            can_disable = any(
                self._row_enabled(r) and not self._row_locked(r) for r in rows
            )
            item(
                "Disable" + suffix,
                lambda: self.bulk(key, rows, False),
                can_disable and not busy,
                busy_tip if busy else
                (None if can_disable else "Already disabled, or locked by the game"),
            )
            item(
                "Enable" + suffix,
                lambda: self.bulk(key, rows, True),
                can_enable and not busy,
                busy_tip if busy else (None if can_enable else "Already active"),
            )
            if key == "base_plugins":
                # Brief 85: Mark/Unmark only on base, non-locked plugin rows.
                # Custom keeps the brief-84 sort-tail behavior, no relocation.
                eligible = [r for r in rows if not self._row_locked(r)]
                # Variant B (brief 85): a disable outranks a GENERATED mark.
                # Mark rides enabled rows only; row["enabled"] already reflects
                # the effective disable (disk + staged removeContent). Unmark
                # stays available on any eligible row to clear a dormant mark.
                active = [r for r in eligible if self._row_enabled(r)]
                marks = self.app.settings.generative_plugins()
                gen_off = self.app.settings.generative_off()
                names = [r["name"] for r in eligible]
                gen = [
                    n for n in names
                    if mlox_sort.is_pinned_tail(n, marks, gen_off)
                ]
                gen_set = set(gen)
                ungen = [r["name"] for r in active if r["name"] not in gen_set]
                gsuffix = " (%d)" % len(eligible) if len(eligible) > 1 else ""
                if not eligible:
                    mark_tip = "Locked rows cannot be marked"
                elif not active:
                    mark_tip = "Disabled plugins cannot be marked generated"
                elif not ungen:
                    mark_tip = "Already marked generated"
                else:
                    mark_tip = None
                menu.append(Gtk.SeparatorMenuItem())
                item(
                    "Mark as generated" + gsuffix,
                    lambda: self.set_generated(key, ungen, True),
                    bool(ungen) and not busy,
                    busy_tip if busy else mark_tip,
                )
                item(
                    "Unmark generated" + gsuffix,
                    lambda: self.set_generated(key, gen, False),
                    bool(gen) and not busy,
                    busy_tip if busy else (
                        "Locked rows cannot be marked" if not eligible
                        else (None if gen else "Not marked generated")),
                )
            if key == "base_paths":
                inherited = [
                    x
                    for x in rows
                    if getattr(x, "kind", None) == "inherited" and x.rule
                ]
                if inherited:
                    menu.append(Gtk.SeparatorMenuItem())
                    item(
                        "Remove parent rule '%s'" % inherited[0].rule,
                        lambda: self.remove_rule(inherited[0].rule),
                        not busy,
                        busy_tip if busy else None,
                    )
            menu.append(Gtk.SeparatorMenuItem())
            is_plugins = key.endswith("plugins")
            short_label = "Copy plugin name" if is_plugins else "Copy relative path"
            short_tip = (
                "Copy the file name used in removeContent"
                if is_plugins
                else "Copy the path relative to its root, without the data leaf"
            )
            item(
                short_label,
                lambda: self.copy_path(rows[0]),
                bool(self._row_short_value(rows[0])),
                short_tip,
            )
            full = self._row_full_path(rows[0])
            item(
                "Copy full path",
                lambda: self.copy_full_path(rows[0]),
                bool(full),
                "Copy the absolute path on disk"
                if full
                else "No location on disk is known for this entry",
            )
            target = self._row_path(rows[0])
            exists = bool(target) and self.app.isdir(target)
            menu.append(Gtk.SeparatorMenuItem())
            item(
                "Open in File Manager",
                lambda: self.open_folder(rows[0]),
                exists,
                None if exists else "Folder does not exist on disk",
            )
            if key in ("base_paths", "custom_paths"):
                entry, reason = self._browser_entry_cached(rows[0], key)
                url = entry.get("url") if entry else ""
                # A cold session cache is no verdict (brief 01): the item
                # stays clickable and the click queries in a worker.
                cold = entry is None and not reason
                menu.append(Gtk.SeparatorMenuItem())
                item(
                    "Open in Browser",
                    lambda: self.browse_mod(rows[0], key),
                    bool(url) or cold,
                    None if url else (
                        reason or (
                            "Reads the installed-mods cache in the background, "
                            "then opens the page"
                            if cold else "No browser url is known for this mod"
                        )
                    ),
                )
        else:
            item("Nothing under the cursor", lambda: None, False)
        if key == "custom_paths":
            model = tree.get_model()
            header = False
            if found:
                it = model.get_iter(found[0])
                header = bool(model.get_value(it, T_HEADER))
            sel_paths = sel.get_selected_rows()[1]
            check_paths = sel_paths or ([found[0]] if found else [])
            nested = any(
                not self._top_level_row(model, model.get_iter(p))
                for p in check_paths
            )
            targets, reason = self._umo_remove_targets(rows, header, nested)
            menu.append(Gtk.SeparatorMenuItem())
            label, cb, sensitive, tip = self._custom_remove_slot(
                rows, targets, reason, header, nested
            )
            item(label, cb, sensitive, tip)
        _popup_menu(menu, sel, event)
        return True

    @staticmethod
    def _top_level_row(model, it):
        """Top of the mod tree: the parent is a group header or the root.

        Position, never has_children: a single-folder mod collapses to a
        childless top row and stays removable; a collapsed path deeper than
        custom/umo/<Mod> is still the top row of its mod.
        """
        parent = model.iter_parent(it)
        return parent is None or bool(model.get_value(parent, T_HEADER))

    def _umo_remove_targets(self, rows, header=False, nested=False,
                            umo_only=True):
        """Whole-mod targets under custom/umo, or the reason removal is blocked.

        Only the top-level row of a mod qualifies; any child row in the
        selection blocks the whole item, nothing is silently dropped.
        Resolution starts at settings mods_dir; no pack name is hardcoded.
        umo_only=False widens the roots to manual custom/ mods for the trash
        slot; the umo tree as a whole is never a target.
        """
        if self.app.is_busy():
            return [], "A terminal job is already running"
        if not rows:
            return [], ("Group headers are not mods" if header
                        else "Select mod rows under custom/umo first")
        if nested:
            return [], "Select the top-level folder of the mod"
        mods_dir = self.app.mods_dir
        if not mods_dir:
            return [], "Set the mods folder on step 1 first"
        base = os.path.join(mods_dir, "custom", "umo") if umo_only else \
            os.path.join(mods_dir, "custom")
        targets = {}
        for node in rows:
            inside = []
            for p in getattr(node, "paths", None) or []:
                rel = os.path.relpath(p, base)
                if rel.startswith(".."):
                    continue
                parts = [c for c in rel.split(os.sep) if c not in (".", "")]
                if not parts:
                    continue
                if umo_only:
                    inside.append((parts[0], os.path.join(base, parts[0])))
                elif parts[0] == "umo":
                    if len(parts) > 1:
                        inside.append(
                            (parts[1], os.path.join(base, "umo", parts[1]))
                        )
                else:
                    inside.append((parts[0], os.path.join(base, parts[0])))
            if not inside:
                return [], (
                    "Only mods under custom/umo can be removed with umo"
                    if umo_only else
                    "Only mod folders under custom/ can be moved to trash"
                )
            for name, path in inside:
                targets.setdefault(name, path)
        for path in sorted(targets.values()):
            if not self.app.isdir(path):
                return [], "The mod folder is not on disk: " + path
        return sorted(targets.items()), ""

    def _custom_remove_slot(self, rows, targets, reason, header=False,
                            nested=False):
        """(label, callback, sensitive, tip) of the custom removal slot.

        Unmanaged mods (manual custom/ folders, or custom/umo folders the
        warm umo index no longer lists) get Move to trash: umo remove would
        fail on a mod the modlist does not carry. A mixed selection blocks
        with a reason, like the nested-row rule.
        """
        kinds = [self._custom_management(r) for r in rows]
        # The umo-root membership verdict is superseded by the management
        # classification; guard reasons (busy, nested, headers) still stand.
        open_reason = "" if reason == (
            "Only mods under custom/umo can be removed with umo"
        ) else reason
        if rows and not open_reason and all(k == "unmanaged" for k in kinds):
            trash, treason = self._umo_remove_targets(
                rows, header, nested, umo_only=False
            )
            suffix = " (%d)" % len(trash) if len(trash) > 1 else ""
            return (
                "Move to trash" + suffix,
                lambda: self.app.trash_custom_mods(trash),
                not treason,
                treason or "Move the unmanaged mod folders to the trash",
            )
        if rows and not open_reason and "unmanaged" in kinds and "managed" in kinds:
            reason = "Mixed managed and unmanaged mods: act on them separately"
        suffix = " (%d)" % len(targets) if len(targets) > 1 else ""
        return (
            "Remove with umo" + suffix,
            lambda: self.app.remove_custom_mods(targets),
            bool(targets) and not reason,
            reason or "Remove the mod via umo; optionally move its folders to the trash",
        )

    def _update_info(self):
        m = self.app.model
        if not m:
            return
        orph = sum(1 for r in self.rows["base_plugins"] if r["orphan"])
        off = sum(1 for r in self.rows["base_plugins"] if not r["enabled"])
        stale = sum(1 for r in self.rule_report if r.get("stale"))
        replaced = sum(1 for n in self.nodes["base_paths"] if n.replaced)
        staged = self.app.pending_edits().count()
        text = (
            "Base paths: %d, custom: %d, disabled plugins: %d, missing on disk: %d, "
            "outdated removeData: %d, replaced: %d, staged: %d"
            % (
                len(m["base_paths"]),
                len(m["custom_paths"]),
                off,
                orph,
                stale,
                replaced,
                staged,
            )
        )
        if self.info.get_text() != text:
            self.info.set_text(text)

    def _show_items(self, path):
        """Open the parent folder with this file selected, via FileManager1."""
        try:
            uri = Gio.File.new_for_path(path).get_uri()
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(
                bus,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1",
                None,
            )
            proxy.call_sync(
                "ShowItems",
                GLib.Variant("(ass)", ([uri], "")),
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
            return True
        except GLib.Error:
            return False

    def open_folder(self, row):
        folder = self._row_path(row)
        if not folder:
            self.app.say("No folder is known for this entry.")
            return
        if not os.path.isdir(folder):
            self.app.say("Folder does not exist on disk: " + folder)
            return
        if isinstance(row, dict):
            target = self._resolve_plugin_file(folder, row["name"])
            if target and self._show_items(target):
                self.app.say("Opened: " + target)
                return
        try:
            subprocess.Popen(
                sandbox.host_command(["xdg-open", folder]),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.app.say("Opened: " + folder)
            return
        except (OSError, ValueError):
            pass
        uri = Gio.File.new_for_path(folder).get_uri()
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
            self.app.say("Opened: " + folder)
        except GLib.Error as exc:
            self.app.say("Could not open folder: %s" % exc.message)

    def _browser_target(self, row, key):
        """(pack, root, path, reason) for the browser item, cache-independent.

        A non-empty reason is structural: only mod folders open in the
        browser, and the row must carry a known folder.
        """
        if key == "custom_paths":
            pack = "custom"
            root = os.path.join(self.app.mods_dir or "", "custom", "umo")
        elif key == "base_paths":
            pack = self.app.current_list()
            root = (self.app.model or {}).get("root_dir") or os.path.join(
                self.app.mods_dir or "", pack
            )
        else:
            return None, None, None, "Only mod folders open in the browser"
        path = self._row_path(row)
        if not path:
            return None, None, None, "No folder is known for this entry"
        return pack, root, path, ""

    def _browser_match(self, index, path, root):
        """Match the row's folder chain against one cache index.

        A None index is the cold-cache loading state: no entry and no reason
        yet, the caller resolves it in a worker (brief 01).
        """
        if index is None:
            return None, ""
        if index.get("empty_cache"):
            return None, "cache empty, run umo sync"
        if not index["by_dir"]:
            return None, "No installed-mod cache for this list - sync it with umo"
        rel = os.path.relpath(path, root)
        if not rel.startswith(".."):
            for comp in rel.split(os.sep):
                entry = index["by_dir"].get(comp)
                if entry:
                    return entry, ""
        return None, "This folder is not a cached mod of the list"

    def _browser_entry(self, row, key):
        """(entry, reason) for the mod under this row, from the cache-query index.

        Identity/display come from umo_mods (keyed by name); matching to the row
        is by the mod folder (dir). base_paths matches the active pack's .mods,
        custom_paths matches custom.mods. A query failure or an unmatched folder
        yields no entry and a reason for the disabled item's tooltip.

        Runs query(): background workers only (brief 01). The context menu
        reads the session cache via _browser_entry_cached instead.
        """
        pack, root, path, reason = self._browser_target(row, key)
        if reason:
            return None, reason
        tools = getattr(self.app, "tools", None)
        try:
            index = umo_mods.query(tools.get("umo") if tools else "", pack)
        except RuntimeError as exc:
            return None, str(exc)
        return self._browser_match(index, path, root)

    def _browser_entry_cached(self, row, key):
        """Menu-time variant: the session cache only, never launches umo."""
        pack, root, path, reason = self._browser_target(row, key)
        if reason:
            return None, reason
        return self._browser_match(umo_mods.cached(pack), path, root)

    def browse_mod(self, row, key):
        """Open in Browser: the cache query runs in a worker (brief 01).

        app.umo_query carries the request note on the statusbar/header; the
        page opens on resolution, a failure or a missing url reports its
        reason on the status line.
        """
        pack, root, path, reason = self._browser_target(row, key)
        if reason:
            self.app.say(reason)
            return
        tools = getattr(self.app, "tools", None)
        binary = tools.get("umo") if tools else ""

        def work():
            try:
                index = self.app.umo_query(binary, pack)
            except RuntimeError as exc:
                GLib.idle_add(self.app.say, str(exc))
                return
            entry, reason = self._browser_match(index, path, root)
            url = entry.get("url") if entry else ""

            def finish():
                if url:
                    self.open_in_browser(url)
                else:
                    self.app.say(reason or "No browser url is known for this mod")
                return False

            GLib.idle_add(finish)

        threading.Thread(target=work, daemon=True).start()

    def open_in_browser(self, url):
        """Open the mod's page via gtk_show_uri, falling back to the host shim."""
        if not url:
            self.app.say("No browser url is known for this mod.")
            return
        try:
            Gtk.show_uri_on_window(self.app.win, url, Gdk.CURRENT_TIME)
            self.app.say("Opened: " + url)
            return
        except GLib.Error:
            pass
        try:
            subprocess.Popen(
                sandbox.host_command(["xdg-open", url]),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.app.say("Opened: " + url)
        except (OSError, ValueError):
            self.app.say("Could not open " + url)

    def _to_clipboard(self, value):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(value, -1)
        self.app.say("Copied: " + value)

    def copy_path(self, row):
        value = self._row_short_value(row)
        if not value:
            self.app.say("Nothing to copy for this entry.")
            return
        self._to_clipboard(value)

    def copy_full_path(self, row):
        value = self._row_full_path(row)
        if not value:
            self.app.say("No location on disk is known for this entry.")
            return
        self._to_clipboard(value)

    def set_generated(self, key, names, generated):
        """Stage GENERATED marks for base plugin rows (brief 85).

        settings and the TOML stay untouched until Apply; the staged
        membership drives the next dry run. The State column shows Pending
        (Pending wins), repainted in place through the same mechanism as a
        checkbox disable (selection and scroll survive).
        """
        pending = self.app.pending_edits()
        marks = self.app.settings.generative_plugins()
        gen_off = self.app.settings.generative_off()
        for name in names:
            persisted = mlox_sort.is_pinned_tail(name, marks, gen_off)
            pending.stage_generated(name, generated, persisted)
        self.patch_pending("generated", names)
        self.refresh_pending()
        self.app.say("Staged changes: %d" % pending.count())

    def sort(self, *_):
        if self.app.is_busy():
            self.app.say(BUSY_MSG)
            return
        if not self._rules_ok:
            self.app.say(
                "Load MLOX rules, MOMW seeds and the MLOX CLI on step 1 first."
            )
            return
        if not self.app._require_baseline("Sort"):
            return
        self.app.run_sort_async(self._show_merge)

    def _show_merge(self, result):
        dlg = MergeDialog(self.app, result)
        answer = dlg.run()
        dlg.destroy()
        if answer == Gtk.ResponseType.OK and not getattr(result, "errors", None):
            if not self.app._require_baseline("Apply"):
                return
            # Brief 65: the preview rides the run's TOML snapshot; an external
            # edit between run and Apply is refused with a reason, never a
            # silent lost-update. Content comparison, not mtime alone.
            path = Path(self.app.settings["customizations"])
            try:
                live = path.read_text("utf-8") if path.is_file() else ""
            except (OSError, UnicodeDecodeError):
                live = None
            if live != result.base_text:
                conflict = TomlConflictDialog(self.app)
                choice = conflict.run()
                conflict.destroy()
                if choice == Gtk.ResponseType.OK:
                    self.app.run_sort_async(self._show_merge)
                else:
                    self.app.say(
                        "Apply cancelled - the file changed on disk; "
                        "nothing was written.")
                return
            # Owner decision (brief 10): prompt even when the sort is idempotent -
            # openmw.cfg may still be stale, so an unchanged TOML is not a reason
            # to skip the Rebuild offer.
            commit_toml(self.app.settings["customizations"], result.toml)
            # Brief 85: the relocation bytes rode the staged membership, so
            # the generated stage persists to settings and clears here too.
            self.app.persist_generated_stage()
            self.app.reload_mods(quiet=True)
            self.app.say("Applied. Press Rebuild Config to regenerate openmw.cfg.")
            self.app.run_after_migration(self._prompt_rebuild)
        else:
            self.app.say("Dry-run finished - file unchanged.")

    def _prompt_rebuild(self):
        """Offer Rebuild Config after a real Apply; consent reuses the button path."""
        pack = self.app.current_list()
        if not pack or getattr(self, "_rebuild_prompt_open", False):
            return
        self._rebuild_prompt_open = True
        try:
            dlg = RebuildPromptDialog(self.app, pack)
            answer = dlg.run()
            dlg.destroy()
        finally:
            self._rebuild_prompt_open = False
        if answer == Gtk.ResponseType.OK:
            self.app.run_configurator(pack)
            return
        from momw_integrator import freshness

        # Later owes the rebuild (brief 76): the debt rides the step-3 chip,
        # never a Next blocker; a clean Rebuild settles it via acknowledge.
        freshness.tracker().reopen(pack)
        self.app._sync_actions()
        self.app.say("Rebuild postponed - use Rebuild Config on step 3 to apply it.")
