"""Rule order dialog: plugin rules and data path rules in separate tabs.

Rows are grouped by scope (Shared, then the selected pack) with fold/unfold
headers, mirroring the New/Existing mods mechanism: flat ListStore, arrow in a
fixed slot inside StrikeCellRenderer, whole-row band, no native expanders.
Group order is fixed; only the order inside a group is editable.
"""

from gi.repository import Gtk

from gui.screens.mods_view import _blend_rgba, _rgba_hex
from gui.screens.rule_migration import ARROW_OPEN, ARROW_SHUT, MARKER_WIDTH
from gui.strike import StrikeCellRenderer
from gui.widgets import bold, button, dim, hbox, scrolled, spacer
from momw_integrator import rule_paths

C_NUM, C_NAME, C_SECOND, C_HEADER, C_GROUP, C_FG, C_BG = range(7)
GROUP_SHARED = "shared"
GROUP_PACK = "pack"


class _OrderBlock(Gtk.Box):
    """One reorderable, scope-grouped list inside its own notebook tab."""

    def __init__(self, hint, names, defaults, scopes, group_of, pack_title):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(12)
        self.defaults = defaults
        self.scopes = scopes
        self.pack_title = pack_title
        self.collapsed = set()
        self.groups = {
            GROUP_SHARED: [n for n in names if group_of(n) == GROUP_SHARED],
            GROUP_PACK: [n for n in names if group_of(n) == GROUP_PACK],
        }
        self.pack_start(dim(hint, wrap=True), False, False, 0)

        self.store = Gtk.ListStore(str, str, str, bool, str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_show_expanders(False)

        num = StrikeCellRenderer()
        num.set_property("xalign", 1.0)
        nc = Gtk.TreeViewColumn("#")
        nc.pack_start(num, True)
        nc.add_attribute(num, "foreground", C_FG)
        nc.add_attribute(num, "background", C_BG)
        nc.set_cell_data_func(num, self._num_cell)
        nc.set_min_width(40)
        self.tree.append_column(nc)

        nr = StrikeCellRenderer()
        nr.marker_slot = MARKER_WIDTH
        self.name_col = Gtk.TreeViewColumn("Rule file")
        self.name_col.pack_start(nr, True)
        self.name_col.add_attribute(nr, "foreground", C_FG)
        self.name_col.add_attribute(nr, "background", C_BG)
        self.name_col.set_cell_data_func(nr, self._name_cell)
        self.name_col.set_expand(True)
        self.tree.append_column(self.name_col)
        self.pack_start(scrolled(self.tree, 150), True, True, 0)

        self.note = dim("")
        self.pack_start(self.note, False, False, 0)

        bar = hbox(spacing=6)
        self.up = button("Up", lambda *_: self.move(-1), tip="Apply this file earlier")
        self.down = button(
            "Down",
            lambda *_: self.move(1),
            tip="Apply this file later, overriding earlier ones",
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
        self.render()

    def _skin(self):
        ctx = self.tree.get_style_context()
        ok_base, base = ctx.lookup_color("theme_base_color")
        ok_fore, fore = ctx.lookup_color("theme_fg_color")
        if not (ok_base and ok_fore):
            return "", ""
        band = _rgba_hex(_blend_rgba(base, fore, 0.07))
        label = _rgba_hex(_blend_rgba(fore, base, 0.28))
        return label, band

    def _title(self, group):
        return "Shared" if group == GROUP_SHARED else self.pack_title

    def render(self):
        skin_fg, band = self._skin()
        self.store.clear()
        n = 0
        for group in (GROUP_SHARED, GROUP_PACK):
            members = self.groups[group]
            self.store.append(
                ["", self._title(group), "%d file(s)" % len(members),
                 True, group, skin_fg, band]
            )
            if group in self.collapsed:
                continue
            for name in members:
                n += 1
                self.store.append(
                    [str(n), name, self.scopes.get(name, ""),
                     False, group, "", ""]
                )
        total = sum(len(m) for m in self.groups.values())
        self.note.set_text(
            "%d file(s)" % total if total else "No matching rule files yet."
        )
        self._sync_buttons()

    def _num_cell(self, column, cell, model, it, _data):
        cell.lines = [model.get_value(it, C_NUM)]
        cell.bold = False
        cell.italic = False
        cell.marker = None
        cell.marker_slot = 0

    def _name_cell(self, column, cell, model, it, _data):
        header = model.get_value(it, C_HEADER)
        cell.lines = [model.get_value(it, C_NAME), model.get_value(it, C_SECOND)]
        cell.bold = header
        cell.bold_to = 1 if header else None
        cell.italic = True
        cell.italic_from = 1
        cell.strike_first = False
        cell.marker_slot = MARKER_WIDTH
        if header:
            group = model.get_value(it, C_GROUP)
            cell.marker = ARROW_SHUT if group in self.collapsed else ARROW_OPEN
        else:
            cell.marker = None

    def _fold_click(self, tree, event):
        if event.button != 1:
            return False
        found = tree.get_path_at_pos(int(event.x), int(event.y))
        if not found:
            return False
        path, column, cell_x, _cell_y = found
        if column is not self.name_col or cell_x > MARKER_WIDTH + 6:
            return False
        it = self.store.get_iter(path)
        if not self.store.get_value(it, C_HEADER):
            return False
        group = self.store.get_value(it, C_GROUP)
        if group in self.collapsed:
            self.collapsed.discard(group)
        else:
            self.collapsed.add(group)
        self.render()
        return True

    def _selected_member(self):
        model, it = self.tree.get_selection().get_selected()
        if it is None or model.get_value(it, C_HEADER):
            return None
        group = model.get_value(it, C_GROUP)
        name = model.get_value(it, C_NAME)
        return group, self.groups[group].index(name)

    def _sync_buttons(self):
        sel = self._selected_member()
        if sel is None:
            self.up.set_sensitive(False)
            self.down.set_sensitive(False)
            return
        _group, index = sel
        size = len(self.groups[_group])
        self.up.set_sensitive(index > 0)
        self.down.set_sensitive(index < size - 1)

    def move(self, delta):
        sel = self._selected_member()
        if sel is None:
            return
        group, index = sel
        members = self.groups[group]
        j = index + delta
        if not 0 <= j < len(members):
            return
        members[index], members[j] = members[j], members[index]
        self.render()
        for row in self.store:
            if not row[C_HEADER] and row[C_NAME] == members[j]:
                self.tree.get_selection().select_path(row.path)
                break

    def reset(self, *_):
        for group, members in self.groups.items():
            ordered = [n for n in self.defaults if n in members]
            ordered += [n for n in members if n not in ordered]
            self.groups[group] = ordered
        self.render()

    def names(self):
        return self.groups[GROUP_SHARED] + self.groups[GROUP_PACK]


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

        pack = app.current_list() or None
        directory = rule_paths.mlox_dir()

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        area.pack_start(bold("Applied top to bottom"), False, False, 0)
        area.pack_start(
            dim("Selected pack: %s" % (pack or "none")), False, False, 0
        )
        area.pack_start(
            dim(
                "Later files override earlier decisions. mlox_base.txt and "
                "mlox_user.txt are shared by all packs; mlox_my_rules.txt and "
                "mlox_*.d.txt belong to the selected pack and live in its "
                "subfolder.",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        plugin_names = rule_paths.ordered_names(pack=pack)
        if pack and rule_paths.MY_RULES_NAME not in plugin_names:
            pos = len([n for n in plugin_names if n in rule_paths.DEFAULT_ORDER])
            plugin_names.insert(pos, rule_paths.MY_RULES_NAME)
        data_names = rule_paths.ordered_data_names(pack=pack)
        if pack and not data_names:
            data_names = [rule_paths.DATA_FALLBACK_NAME]
        data_defaults = rule_paths.discover_data(pack=pack)
        if pack and not data_defaults:
            data_defaults = [rule_paths.DATA_FALLBACK_NAME]

        def plugin_group(name):
            return GROUP_PACK if name == rule_paths.MY_RULES_NAME else GROUP_SHARED

        def data_group(_name):
            return GROUP_PACK

        pack_title = pack or "no pack selected"
        self.plugin_block = _OrderBlock(
            "Plugin load-order rules. mlox_my_rules.txt keeps its special role: its "
            "[NearEnd] means the absolute end of the plugin order.",
            plugin_names,
            rule_paths.DEFAULT_ORDER,
            {n: self._scope_line(directory, pack, n, False) for n in plugin_names},
            plugin_group,
            pack_title,
        )
        self.data_block = _OrderBlock(
            "Data path rules. [Order] accepts full paths and wildcards. [NearEnd] "
            "works in every mlox_*.d.txt file and means the absolute end of the "
            "data path order - the same semantics mlox_my_rules.txt has for plugins.",
            data_names,
            data_defaults,
            {n: self._scope_line(directory, pack, n, True) for n in data_names},
            data_group,
            pack_title,
        )

        nb = Gtk.Notebook()
        plugin_tab = Gtk.Label(label="Plugin rules  (%d)" % len(plugin_names))
        plugin_tab.set_tooltip_text("mlox_*.txt - plugin load-order rules")
        data_tab = Gtk.Label(label="Data path rules  (%d)" % len(data_names))
        data_tab.set_tooltip_text("mlox_*.d.txt - data path rules")

        nb.append_page(self.plugin_block, plugin_tab)
        nb.append_page(self.data_block, data_tab)
        # GTK3 replaced set_tab_label_packing with child properties.
        for page in (self.plugin_block, self.data_block):
            nb.child_set_property(page, "tab-expand", True)
            nb.child_set_property(page, "tab-fill", True)
        area.pack_start(nb, True, True, 0)

        area.pack_start(
            dim("Shared folder: %s" % directory, wrap=True), False, False, 0
        )
        area.pack_start(
            dim(
                "Pack folder: %s"
                % (directory / pack if pack else "none selected"),
                wrap=True,
            ),
            False,
            False,
            0,
        )
        from gui.icons import decorate_dialog
        decorate_dialog(self)
        self.show_all()

    @staticmethod
    def _scope_line(directory, pack, name, is_data):
        per_pack = is_data or name == rule_paths.MY_RULES_NAME
        if per_pack:
            label = pack or "no pack selected"
            path = directory / pack / name if pack else directory / name
        else:
            label = "shared"
            path = directory / name
        if not path.is_file():
            state = "not created"
        elif not path.read_text(encoding="utf-8", errors="replace").strip():
            state = "empty"
        else:
            state = ""
        return "%s, %s" % (label, state) if state else label

    def names(self):
        return self.plugin_block.names(), self.data_block.names()
