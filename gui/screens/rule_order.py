"""Rule order dialog: plugin rules and data path rules in separate tabs."""

from gi.repository import Gtk

from gui.widgets import bold, button, dim, hbox, scrolled, spacer
from momw_integrator import rule_paths


class _OrderBlock(Gtk.Box):
    """One reorderable list. Lives inside its own notebook tab."""

    def __init__(self, hint, names, defaults):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_border_width(12)
        self.defaults = defaults
        self.pack_start(dim(hint, wrap=True), False, False, 0)

        self.store = Gtk.ListStore(str, str)
        self.tree = Gtk.TreeView(model=self.store)
        num = Gtk.CellRendererText()
        num.set_property("xalign", 1.0)
        nc = Gtk.TreeViewColumn("#", num, text=0)  # pyright: ignore[reportCallIssue]
        nc.set_min_width(40)
        self.tree.append_column(nc)
        self.tree.append_column(
            Gtk.TreeViewColumn("Rule file", Gtk.CellRendererText(), text=1)  # pyright: ignore[reportCallIssue]
        )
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

    def set_names(self, names):
        self.store.clear()
        for name in names:
            self.store.append(["", name])
        self._renumber()
        if len(self.store):
            self.tree.get_selection().select_path(Gtk.TreePath(0))
            self.note.set_text("%d file(s)" % len(self.store))
        else:
            self.note.set_text("No matching files in the MLOX folder yet.")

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

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        area.pack_start(bold("Applied top to bottom"), False, False, 0)
        area.pack_start(
            dim(
                "Later files override earlier decisions. Both kinds live in the same "
                "folder and are told apart by the .d.txt suffix.",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        plugin_names = rule_paths.ordered_names()
        data_names = rule_paths.ordered_data_names()

        self.plugin_block = _OrderBlock(
            "Plugin load-order rules. mlox_my_rules.txt keeps its special role: its "
            "[NearEnd] means the absolute end of the plugin order.",
            plugin_names,
            rule_paths.DEFAULT_ORDER,
        )
        self.data_block = _OrderBlock(
            "Data path rules. [Order] accepts full paths and wildcards. [NearEnd] "
            "works in every mlox_*.d.txt file and means the absolute end of the "
            "data path order - the same semantics mlox_my_rules.txt has for plugins.",
            data_names,
            rule_paths.DATA_DEFAULT_ORDER,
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
            dim("Folder: %s" % rule_paths.mlox_dir(), wrap=True), False, False, 0
        )
        from gui.icons import decorate_dialog
        decorate_dialog(self)
        self.show_all()

    def names(self):
        return self.plugin_block.names(), self.data_block.names()
