"""Rule order dialog: plugin rules and data path rules in separate tabs.

One applied order per tab: shared mlox_base.txt / mlox_user.txt always first
and immovable, then one fold/unfold group per installed pack holding only that
pack's individual rule files. Flat ListStore, arrow in a fixed slot inside
StrikeCellRenderer, whole-row band on headers only, no native expanders.
Group order is fixed; only the order inside a group is editable. Row identity
is (pack, file name). Per-pack order persists as sections in the shared yml.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

from gui.screens.mods_view import _rgba_hex
from gui.screens.rule_migration import ARROW_OPEN, ARROW_SHUT, MARKER_WIDTH
from gui.strike import StrikeCellRenderer
from gui.widgets import bold, button, dim, hbox, scrolled, spacer
from momw_integrator import rule_paths
from momw_integrator.text import plural
from momw_integrator.theme import mix

C_NUM, C_NAME, C_HEADER, C_PACK, C_FG, C_BG, C_TIP = range(7)
TABLE_HEIGHT = 110


class _OrderBlock(Gtk.Box):
    """One reorderable, pack-grouped list inside its own notebook tab."""

    def __init__(self, hint, shared, groups, defaults, tips):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(12)
        self.shared = list(shared)
        self.groups = {pack: list(names) for pack, names in groups}
        self.defaults = defaults
        self.tips = tips
        self.collapsed = set()
        self.pack_start(dim(hint, wrap=True), False, False, 0)

        self.store = Gtk.ListStore(str, str, bool, str, str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_show_expanders(False)
        self.tree.set_tooltip_column(C_TIP)
        self.tree.get_selection().set_select_function(self._selectable)

        num = StrikeCellRenderer()
        num.center = True
        nc = Gtk.TreeViewColumn("#")
        nc.pack_start(num, True)
        nc.set_cell_data_func(num, self._num_cell)
        nc.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        nc.set_alignment(0.5)
        self.tree.append_column(nc)

        nr = StrikeCellRenderer()
        nr.marker_slot = MARKER_WIDTH
        self.name_col = Gtk.TreeViewColumn("Rule file")
        self.name_col.pack_start(nr, True)
        self.name_col.set_cell_data_func(nr, self._name_cell)
        self.name_col.set_expand(True)
        self.tree.append_column(self.name_col)
        sw = scrolled(self.tree, TABLE_HEIGHT)
        sw.set_max_content_height(TABLE_HEIGHT)
        sw.set_propagate_natural_height(False)
        self.pack_start(sw, True, True, 0)

        self.note = dim("")
        self.pack_start(self.note, False, False, 0)

        bar = hbox(spacing=6)
        self.up = button(
            "Up", lambda *_: self.move(-1),
            tip="Apply this file earlier (Alt+Up)",
        )
        self.down = button(
            "Down",
            lambda *_: self.move(1),
            tip="Apply this file later, overriding earlier ones (Alt+Down)",
        )
        bar.pack_start(self.up, False, False, 0)
        bar.pack_start(self.down, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        bar.pack_start(
            button(
                "Default order",
                self.reset,
                tip="Restore the default ordering inside each group",
            ),
            False,
            False,
            0,
        )
        self.pack_start(bar, False, False, 0)
        self.tree.get_selection().connect("changed", lambda *_: self._sync_buttons())
        self.tree.connect("button-press-event", self._fold_click)
        self.tree.connect("key-press-event", self._key_move)
        self.tree.connect("row-activated", self._row_activated)
        self._initial = self._snapshot()
        self.on_dirty = None
        self.on_edit = None
        self._setup_dnd()
        self.render()

    def _snapshot(self):
        return (
            list(self.shared),
            {p: list(n) for p, n in self.groups.items()},
        )

    def _mark_dirty(self):
        if self.on_dirty is not None:
            self.on_dirty(self._snapshot() != self._initial)

    def _key_move(self, _tree, event):
        if not event.state & Gdk.ModifierType.MOD1_MASK:
            return False
        if event.keyval == Gdk.KEY_Up:
            self.move(-1)
            return True
        if event.keyval == Gdk.KEY_Down:
            self.move(1)
            return True
        return False

    def _setup_dnd(self):
        target = Gtk.TargetEntry.new("text/x-momw-rule", Gtk.TargetFlags.SAME_WIDGET, 0)
        self.tree.enable_model_drag_source(
            Gdk.ModifierType.BUTTON1_MASK, [target], Gdk.DragAction.MOVE
        )
        self.tree.enable_model_drag_dest([target], Gdk.DragAction.MOVE)
        self.tree.connect("drag-data-received", self._drop)

    def _drop(self, tree, context, x, y, data, info, time):
        sel = self._selected_member()
        dest = tree.get_dest_row_at_pos(x, y)
        if sel is None or dest is None:
            Gtk.drag_finish(context, False, False, time)
            return
        path, position = dest
        it = self.store.get_iter(path)
        if self.store.get_value(it, C_HEADER):
            Gtk.drag_finish(context, False, False, time)
            return
        pack, index = sel
        if self.store.get_value(it, C_PACK) != pack:
            Gtk.drag_finish(context, False, False, time)
            return
        members = self._members(pack)
        name = members.pop(index)
        target_name = self.store.get_value(it, C_NAME)
        j = members.index(target_name)
        if position in (Gtk.TreeViewDropPosition.AFTER,
                        Gtk.TreeViewDropPosition.INTO_OR_AFTER):
            j += 1
        members.insert(j, name)
        self.render()
        for row in self.store:
            if not row[C_HEADER] and row[C_PACK] == pack and row[C_NAME] == name:
                self.tree.get_selection().select_path(row.path)
                break
        self._mark_dirty()
        Gtk.drag_finish(context, True, False, time)

    def _selectable(self, selection, model, path, current):
        return not model.get_value(model.get_iter(path), C_HEADER)

    def _skin(self):
        ctx = self.tree.get_style_context()
        ok_base, base = ctx.lookup_color("theme_base_color")
        ok_fore, fore = ctx.lookup_color("theme_fg_color")
        if not (ok_base and ok_fore):
            return "", ""
        band = _rgba_hex(mix(base, fore, 0.07))
        label = _rgba_hex(mix(fore, base, 0.28))
        return label, band

    def render(self):
        skin_fg, band = self._skin()
        self.store.clear()
        n = 0
        for name in self.shared:
            n += 1
            self.store.append(
                [str(n), name, False, "", "", "", self.tips.get(("", name), "")]
            )
        for pack, members in self.groups.items():
            self.store.append(
                ["", pack, True, pack, skin_fg, band, self.tips.get((pack, ""), "")]
            )
            if pack in self.collapsed:
                continue
            for name in members:
                n += 1
                self.store.append(
                    [str(n), name, False, pack, "", "", self.tips.get((pack, name), "")]
                )
        total = len(self.shared) + sum(len(m) for m in self.groups.values())
        self.note.set_text(
            plural(total, "file") if total else "No matching rule files yet."
        )
        self._sync_buttons()

    def _paint(self, cell, model, it):
        fg = model.get_value(it, C_FG)
        bg = model.get_value(it, C_BG)
        cell.set_property("foreground-set", bool(fg))
        if fg:
            cell.set_property("foreground", fg)
        cell.set_property("background-set", bool(bg))
        if bg:
            cell.set_property("background", bg)

    def _num_cell(self, column, cell, model, it, _data):
        cell.lines = [model.get_value(it, C_NUM)]
        cell.bold = False
        cell.italic = False
        cell.marker = None
        cell.marker_slot = 0
        self._paint(cell, model, it)

    def _name_cell(self, column, cell, model, it, _data):
        header = model.get_value(it, C_HEADER)
        cell.lines = [model.get_value(it, C_NAME)]
        cell.bold = header
        cell.bold_to = None
        cell.italic = False
        cell.italic_from = 0
        cell.strike_first = False
        cell.marker_slot = MARKER_WIDTH
        if header:
            pack = model.get_value(it, C_PACK)
            cell.marker = ARROW_SHUT if pack in self.collapsed else ARROW_OPEN
        else:
            cell.marker = None
        self._paint(cell, model, it)

    def _fold_click(self, tree, event):
        if event.button != 1:
            return False
        found = tree.get_path_at_pos(int(event.x), int(event.y))
        if not found:
            return False
        path, column, cell_x, _cell_y = found
        it = self.store.get_iter(path)
        if not self.store.get_value(it, C_HEADER):
            self.tree.get_selection().select_path(path)
            return False
        if column is not self.name_col or cell_x > MARKER_WIDTH + 6:
            return False
        pack = self.store.get_value(it, C_PACK)
        if pack in self.collapsed:
            self.collapsed.discard(pack)
        else:
            self.collapsed.add(pack)
        self.render()
        return True

    def _row_activated(self, _tree, path, _column):
        it = self.store.get_iter(path)
        if self.store.get_value(it, C_HEADER):
            return
        if self.on_edit is not None:
            self.on_edit(
                self.store.get_value(it, C_PACK), self.store.get_value(it, C_NAME)
            )

    def _members(self, pack):
        return self.shared if not pack else self.groups[pack]

    def _selected_member(self):
        model, it = self.tree.get_selection().get_selected()
        if it is None or model.get_value(it, C_HEADER):
            return None
        pack = model.get_value(it, C_PACK)
        name = model.get_value(it, C_NAME)
        return pack, self._members(pack).index(name)

    def _sync_buttons(self):
        sel = self._selected_member()
        if sel is None:
            self.up.set_sensitive(False)
            self.down.set_sensitive(False)
            return
        pack, index = sel
        size = len(self._members(pack))
        self.up.set_sensitive(index > 0)
        self.down.set_sensitive(index < size - 1)

    def move(self, delta):
        sel = self._selected_member()
        if sel is None:
            return
        pack, index = sel
        members = self._members(pack)
        j = index + delta
        if not 0 <= j < len(members):
            return
        members[index], members[j] = members[j], members[index]
        self.render()
        for row in self.store:
            if not row[C_HEADER] and row[C_PACK] == pack and row[C_NAME] == members[j]:
                self.tree.get_selection().select_path(row.path)
                break
        self._mark_dirty()

    def reset(self, *_):
        self.shared = [n for n in rule_paths.SHARED_RULE_NAMES if n in self.shared]
        for pack, members in self.groups.items():
            want = self.defaults.get(pack, [])
            ordered = [n for n in want if n in members]
            ordered += [n for n in members if n not in ordered]
            self.groups[pack] = ordered
        self.render()
        self._mark_dirty()

    def total(self):
        return len(self.shared) + sum(len(m) for m in self.groups.values())


class RuleOrderDialog(Gtk.Dialog):
    def __init__(self, app):
        super().__init__(title="MLOX rule order", transient_for=app.win, modal=True)
        self.app = app
        self.set_default_size(500, 480)
        cancel = self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        cancel.set_tooltip_text("Close without changing the saved order")
        ok = self.add_button("Save order", Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")
        ok.set_tooltip_text("Persist both orders and use them on the next sort")

        directory = rule_paths.mlox_dir()
        packs = [
            m.name for m in getattr(app, "packs", []) or []
            if getattr(m, "installed", False)
        ]
        shared = [
            n for n in rule_paths.SHARED_RULE_NAMES if (directory / n).is_file()
        ]

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        list_box.pack_start(bold("Applied top to bottom"), False, False, 0)
        list_box.pack_start(
            dim(
                "mlox_base.txt and mlox_user.txt are shared by all packs; other "
                "rule files live in their pack's subfolder. Plugin rules are "
                "applied by the MLOX CLI, data path rules by the app. Reorder "
                "with Up/Down, Alt+Up/Down, or drag within a group. Double-click "
                "a file to edit it in this window; shared base/user open read "
                "only. Close or the window cross returns to this list.",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        plugin_groups, plugin_tips, plugin_defaults = [], {}, {}
        data_groups, data_tips, data_defaults = [], {}, {}
        for name in shared:
            plugin_tips[("", name)] = self._tip(directory, None, name, False)
        for pack in packs:
            p_names = [
                n for n in rule_paths.ordered_names(directory, pack)
                if n not in rule_paths.SHARED_RULE_NAMES
            ]
            d_names = rule_paths.ordered_data_names(directory, pack)
            plugin_groups.append((pack, p_names))
            data_groups.append((pack, d_names))
            plugin_tips[(pack, "")] = str(directory / pack)
            data_tips[(pack, "")] = str(directory / pack)
            for n in p_names:
                plugin_tips[(pack, n)] = self._tip(directory, pack, n, False)
            for n in d_names:
                data_tips[(pack, n)] = self._tip(directory, pack, n, True)
            plugin_defaults[pack] = [
                n for n in (rule_paths.MY_RULES_NAME,) if n in p_names
            ] + sorted(n for n in p_names if n != rule_paths.MY_RULES_NAME)
            data_defaults[pack] = sorted(d_names)

        self.plugin_block = _OrderBlock(
            "Plugin load-order rules, applied by the MLOX CLI. Later files win: "
            "pack files reach MLOX in reverse dialog order, since it keeps the "
            "first match. Shared base/user order has no effect here. [NearEnd] "
            "nudges plugins toward the end; it is not a hard pin.",
            shared,
            plugin_groups,
            plugin_defaults,
            plugin_tips,
        )
        self.data_block = _OrderBlock(
            "Data path rules, applied by the app; later files win. [Order] takes "
            "full paths and wildcards. [NearEnd] nudges matching paths toward "
            "the end; explicit rules still win and base paths keep their place.",
            [],
            data_groups,
            data_defaults,
            data_tips,
        )

        nb = Gtk.Notebook()
        plugin_tab = Gtk.Label(label="Plugin rules  (%d)" % self.plugin_block.total())
        plugin_tab.set_tooltip_text("mlox_*.txt - plugin load-order rules")
        data_tab = Gtk.Label(label="Data path rules  (%d)" % self.data_block.total())
        data_tab.set_tooltip_text("mlox_*.d.txt - data path rules")

        nb.append_page(self.plugin_block, plugin_tab)
        nb.append_page(self.data_block, data_tab)
        # GTK3 replaced set_tab_label_packing with child properties.
        for page in (self.plugin_block, self.data_block):
            nb.child_set_property(page, "tab-expand", True)
            nb.child_set_property(page, "tab-fill", True)
        list_box.pack_start(nb, True, True, 0)

        self._dirty = {"plugin": False, "data": False}
        self.plugin_block.on_dirty = lambda d: self._set_dirty("plugin", d)
        self.data_block.on_dirty = lambda d: self._set_dirty("data", d)
        self.plugin_block.on_edit = lambda pack, name: self._edit_rule(pack, name, False)
        self.data_block.on_edit = lambda pack, name: self._edit_rule(pack, name, True)
        self.dirty_note = dim("")
        self.dirty_note.set_no_show_all(True)
        list_box.pack_start(self.dirty_note, False, False, 0)

        self._editor = None
        self._stack = Gtk.Stack()
        self._stack.add_named(list_box, "list")
        area.pack_start(self._stack, True, True, 0)
        self.connect("key-press-event", self._on_key)

        from gui.icons import decorate_dialog
        decorate_dialog(self)
        self.show_all()

    def _edit_rule(self, pack, name, is_data):
        from gui.screens.rule_editor import RuleEditPane

        directory = rule_paths.mlox_dir()
        path = (directory / pack / name) if pack else (directory / name)
        self._close_editor()
        pane = RuleEditPane(self.app, path, pack, is_data,
                            on_saved=self._rule_saved, on_close=self._close_editor,
                            on_title=self.set_title)
        self._editor = pane
        self._stack.add_named(pane, "editor")
        self._stack.set_visible_child_name("editor")
        self.get_action_area().hide()
        self.resize(760, 560)
        pane.show_all()
        pane.view.grab_focus()

    def _close_editor(self):
        if self._editor is None:
            return
        pane, self._editor = self._editor, None
        self._stack.remove(pane)
        pane.destroy()
        self._stack.set_visible_child_name("list")
        self.get_action_area().show()
        self.resize(500, 480)
        self._set_dirty("plugin", self._dirty["plugin"])

    def _on_key(self, _dlg, event):
        if self._editor is not None and event.keyval == Gdk.KEY_Escape:
            self._editor._try_close()
            return True
        return False

    def _rule_saved(self):
        self._refresh_tips()

    def _refresh_tips(self):
        directory = rule_paths.mlox_dir()
        for block, is_data in ((self.plugin_block, False), (self.data_block, True)):
            tips = {}
            for name in block.shared:
                tips[("", name)] = self._tip(directory, None, name, is_data)
            for pack, members in block.groups.items():
                tips[(pack, "")] = str(directory / pack)
                for n in members:
                    tips[(pack, n)] = self._tip(directory, pack, n, is_data)
            block.tips = tips
            block.render()

    def _set_dirty(self, tab, dirty):
        self._dirty[tab] = dirty
        any_dirty = any(self._dirty.values())
        self.set_title(
            "MLOX rule order - unsaved changes" if any_dirty else "MLOX rule order"
        )
        if any_dirty:
            self.dirty_note.set_text("Unsaved changes - Save order to persist them.")
            self.dirty_note.show()
        else:
            self.dirty_note.hide()

    @staticmethod
    def _tip(directory, pack, name, is_data):
        path = (directory / pack / name) if pack else (directory / name)
        if not path.is_file():
            state = "not created"
        elif not path.read_text(encoding="utf-8", errors="replace").strip():
            state = "empty"
        else:
            state = ""
        return "%s, %s" % (path, state) if state else str(path)

    def orders(self):
        return (
            list(self.plugin_block.shared),
            {p: list(n) for p, n in self.plugin_block.groups.items()},
            {p: list(n) for p, n in self.data_block.groups.items()},
        )
