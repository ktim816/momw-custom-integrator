"""Rule order dialog: plugin rules and data path rules in separate tabs."""

from gi.repository import Gtk

from gui.strike import StrikeCellRenderer
from gui.widgets import bold, button, dim, hbox, scrolled, spacer
from momw_integrator import rule_paths


class _OrderBlock(Gtk.Box):
    """One reorderable list. Lives inside its own notebook tab."""

    def __init__(self, hint, names, defaults, scopes):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(12)
        self.defaults = defaults
        self.scopes = scopes
        self.pack_start(dim(hint, wrap=True), False, False, 0)

        self.store = Gtk.ListStore(str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        num = Gtk.CellRendererText()
        num.set_property("xalign", 1.0)
        nc = Gtk.TreeViewColumn("#", num, text=0)  # pyright: ignore[reportCallIssue]
        nc.set_min_width(40)
        self.tree.append_column(nc)
        nr = StrikeCellRenderer()
        name_col = Gtk.TreeViewColumn("Rule file")
        name_col.pack_start(nr, True)
        name_col.set_cell_data_func(nr, self._name_cell)
        name_col.set_expand(True)
        self.tree.append_column(name_col)
        self.pack_start(scrolled(self.tree, 150), True, True, 0)

        self.note = dim("")
        self.pack_start(self.note, False, False, 0)

        bar = hbox(spacing=6)
        bar.pack_start(
            button("Up", lambda *_: self.move(-1), tip="Apply this file earlier"),
            False,
            False,
            0,
        )
        bar.pack_start(
            button(
                "Down",
                lambda *_: self.move(1),
                tip="Apply this file later, overriding earlier ones",
            ),
            False,
            False,
            0,
        )
        bar.pack_start(spacer(), True, True, 0)
        bar.pack_start(
            button(
                "Default order",
                self.reset,
                tip="Restore the default ordering for this tab",
            ),
            False,
            False,
            0,
        )
        self.pack_start(bar, False, False, 0)
        self.set_names(names)

    def _name_cell(self, column, cell, model, it, _data):
        cell.lines = [model.get_value(it, 1), model.get_value(it, 2)]
        cell.bold = False
        cell.italic = True
        cell.italic_from = 1
        cell.strike_first = False

    def set_names(self, names):
        self.store.clear()
        for name in names:
            self.store.append(["", name, self.scopes.get(name, "")])
        self._renumber()
        if len(self.store):
            self.tree.get_selection().select_path(Gtk.TreePath(0))
            self.note.set_text("%d file(s)" % len(self.store))
        else:
            self.note.set_text("No matching rule files yet.")

    def _renumber(self):
        for i, row in enumerate(self.store, start=1):  # pyright: ignore[reportArgumentType]
            row[0] = str(i)

    def move(self, delta):
        sel = self.tree.get_selection()
        model, it = sel.get_selected()
        if it is None:
            return
        assert isinstance(model, Gtk.ListStore)
        i = model.get_path(it).get_indices()[0]
        j = i + delta
        if not 0 <= j < len(model):
            return
        model.swap(it, model.get_iter(Gtk.TreePath(j)))
        self._renumber()
        sel.select_path(Gtk.TreePath(j))

    def reset(self, *_):
        found = [row[1] for row in self.store]
        ordered = [n for n in self.defaults if n in found]
        ordered += [n for n in found if n not in ordered]
        self.set_names(ordered)

    def names(self):
        return [row[1] for row in self.store]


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

        self.plugin_block = _OrderBlock(
            "Plugin load-order rules. mlox_my_rules.txt keeps its special role: its "
            "[NearEnd] means the absolute end of the plugin order.",
            plugin_names,
            rule_paths.DEFAULT_ORDER,
            {n: self._scope_line(directory, pack, n, False) for n in plugin_names},
        )
        self.data_block = _OrderBlock(
            "Data path rules. [Order] accepts full paths and wildcards. [NearEnd] "
            "works in every mlox_*.d.txt file and means the absolute end of the "
            "data path order - the same semantics mlox_my_rules.txt has for plugins.",
            data_names,
            rule_paths.DATA_DEFAULT_ORDER,
            {n: self._scope_line(directory, pack, n, True) for n in data_names},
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
