"""Scope-label gate for the MLOX rule order dialog (brief 15).

Synthetic only: every scenario runs inside a tempfile tree with a stubbed
Settings; live settings and rule dirs are never read for writes. Asserts:
  * every row carries a second scope line matching the rule_paths resolve
    (shared root files vs the selected pack's subfolder);
  * empty seeds read "empty", absent files read "not created";
  * the subtitle names the selected pack and the footer shows BOTH dirs;
  * tab counters and row lists reflect the pack dir composition, including
    unseeded mlox_*.d.txt found by glob;
  * opening the dialog and Default order create no file or directory;
  * Save order (names()) keeps every found per-pack .d.txt;
  * the scope line is italic while the file name stays plain.

Red before the presentation fix (missing scope column / pack resolve is
reported as FAIL, not a crash), green after. Requires an X display (GTK).
Run from the project root:
    python3 tools/check_order_dialog.py
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "rule_order.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango  # noqa: E402

from gui.screens.rule_order import RuleOrderDialog  # noqa: E402
from gui.strike import StrikeCellRenderer  # noqa: E402
from momw_integrator import rule_paths  # noqa: E402

FAILURES = []
MISSING = object()


def check(label, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", label,
                       (" - " + detail) if detail and not ok else ""))
    if not ok:
        FAILURES.append(label)


def try_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except TypeError as exc:
        print("     (unsupported call: %s)" % exc)
        return MISSING


class StubSettings:
    """Point rule_paths at the tempfile tree; isolate live order prefs."""

    root = None
    data = {"mlox_order": [], "mlox_data_order": []}

    def __getitem__(self, key):
        if key == "mlox_dir":
            return str(self.root)
        if key == "order_dir":
            return str(self.root / "order")
        return ""


class StubApp:
    def __init__(self, pack):
        self.win = Gtk.Window()
        self._pack = pack

    def current_list(self):
        return self._pack


def build_tree(root):
    (root / "mlox_base.txt").write_text("[Order]\nbase.esp\n", encoding="utf-8")
    (root / "mlox_user.txt").write_text("[Order]\nuser.esp\n", encoding="utf-8")
    # Legacy root copies: a pack-scoped dialog must NOT read these.
    (root / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nRootLegacy.omwaddon\n", encoding="utf-8")
    (root / "mlox_data_path.d.txt").write_text(
        "[NearEnd]\nroot/legacy\n", encoding="utf-8")
    ihv = root / "ihv-pack"
    ihv.mkdir()
    (ihv / "mlox_my_rules.txt").write_text("", encoding="utf-8")
    (ihv / "mlox_data_path.d.txt").write_text("", encoding="utf-8")
    ev = root / "ev-pack"
    ev.mkdir()
    (ev / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nEVOnly.omwaddon\n", encoding="utf-8")
    (ev / "mlox_data_path.d.txt").write_text("[Order]\nev/data\n", encoding="utf-8")
    (ev / "mlox_extra.d.txt").write_text("[NearEnd]\nev/extra\n", encoding="utf-8")


def pump():
    for _ in range(50):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)


def iter_labels(widget):
    if isinstance(widget, Gtk.Label):
        yield widget.get_text()
    if isinstance(widget, Gtk.Notebook):
        for i in range(widget.get_n_pages()):
            page = widget.get_nth_page(i)
            tab = widget.get_tab_label(page)
            if tab is not None:
                yield from iter_labels(tab)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from iter_labels(child)


def tree_snapshot(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def scope_lines(block):
    """Second scope line per row, or MISSING when the store has no such column."""
    if block.store.get_n_columns() < 3:
        return MISSING
    return {row[1]: row[2] for row in block.store}


def row_names(block):
    return [row[1] for row in block.store]


def open_dialog(pack):
    dlg = try_call(RuleOrderDialog, StubApp(pack))
    if dlg is not MISSING:
        pump()
    return dlg


def presentation_checks(dlg, root, pack, expect_plugin, expect_data):
    texts = list(iter_labels(dlg))
    check("%s: subtitle names the selected pack" % pack,
          any(pack in t and "pack" in t.lower() for t in texts),
          str(texts[:6]))
    check("%s: footer shows the shared dir" % pack,
          any(str(root) in t for t in texts))
    check("%s: footer shows the pack dir" % pack,
          any(str(root / pack) in t for t in texts))
    check("%s: description states the per-pack layout" % pack,
          any("shared by all packs" in t and "belong to the selected pack" in t
              for t in texts))
    check("%s: old same-folder claim gone" % pack,
          not any("same folder" in t for t in texts))
    check("%s: [NearEnd] hint kept" % pack,
          any("[NearEnd]" in t for t in texts))

    nb = next((w for w in iter_containers(dlg) if isinstance(w, Gtk.Notebook)), None)
    if nb is None:
        check("%s: notebook present" % pack, False)
        return
    tabs = [nb.get_tab_label(nb.get_nth_page(i)).get_text()
            for i in range(nb.get_n_pages())]
    check("%s: plugin counter matches composition" % pack,
          any("(%d)" % len(expect_plugin) in t and "Plugin" in t for t in tabs),
          str(tabs))
    check("%s: data counter matches composition" % pack,
          any("(%d)" % len(expect_data) in t and "Data" in t for t in tabs),
          str(tabs))


def iter_containers(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from iter_containers(child)


def scope_checks(dlg, root, pack, expect_plugin, expect_data, empty_names):
    for block, expect, kind in (
        (dlg.plugin_block, expect_plugin, "plugin"),
        (dlg.data_block, expect_data, "data"),
    ):
        check("%s %s: row list matches rule_paths resolve" % (pack, kind),
              row_names(block) == expect,
              "%s != %s" % (row_names(block), expect))
        scopes = scope_lines(block)
        check("%s %s: rows carry a scope line" % (pack, kind),
              scopes is not MISSING)
        if scopes is MISSING:
            continue
        for name in expect:
            line = scopes.get(name, "")
            per_pack = kind == "data" or name == rule_paths.MY_RULES_NAME
            if per_pack:
                check("%s %s: %s owned by pack" % (pack, kind, name),
                      pack in line, line)
            else:
                check("%s %s: %s shared" % (pack, kind, name),
                      line.startswith("shared"), line)
            path = (root / pack / name) if per_pack else root / name
            if not path.is_file():
                check("%s %s: %s not created" % (pack, kind, name),
                      "not created" in line, line)
            elif name in empty_names:
                check("%s %s: %s empty" % (pack, kind, name),
                      "empty" in line, line)


def italic_checks(dlg, pack):
    block = dlg.plugin_block
    func = getattr(block, "_name_cell", None)
    check("%s: scope cell data func exists" % pack, callable(func))
    if not callable(func):
        return
    col = block.tree.get_column(1)
    cell = col.get_cells()[0]
    check("%s: rule file column uses StrikeCellRenderer" % pack,
          isinstance(cell, StrikeCellRenderer))
    if not isinstance(cell, StrikeCellRenderer):
        return
    it = block.store.get_iter_first()
    func(col, cell, block.store, it, None)
    name = block.store.get_value(it, 1)
    scope = block.store.get_value(it, 2) if block.store.get_n_columns() > 2 else ""
    check("%s: cell stacks name + scope line" % pack,
          cell.lines == [name, scope], str(cell.lines))
    check("%s: scope line italic from line 2" % pack,
          cell.italic and getattr(cell, "italic_from", None) == 1)
    plain = try_call(cell._layout, block.tree, name, -1, index=0)
    ital = try_call(cell._layout, block.tree, scope or "x", -1, index=1)
    # A plain layout carries no explicit description (None = inherited font).
    pdesc = plain.get_font_description() if plain is not MISSING else MISSING
    idesc = ital.get_font_description() if ital is not MISSING else None
    ok = (pdesc is not MISSING
          and (pdesc is None or pdesc.get_style() != Pango.Style.ITALIC)
          and idesc is not None and idesc.get_style() == Pango.Style.ITALIC)
    check("%s: only the scope line reaches Pango italic" % pack, ok)


def scenario(root, pack, expect_plugin, expect_data, empty_names):
    print("=== %s" % pack)
    before = tree_snapshot(root)
    dlg = open_dialog(pack)
    check("%s: dialog opens" % pack, dlg is not MISSING)
    if dlg is MISSING:
        return
    presentation_checks(dlg, root, pack, expect_plugin, expect_data)
    scope_checks(dlg, root, pack, expect_plugin, expect_data, empty_names)
    italic_checks(dlg, pack)

    dlg.plugin_block.reset()
    dlg.data_block.reset()
    check("%s: Default order keeps every row" % pack,
          row_names(dlg.plugin_block) == expect_plugin
          and row_names(dlg.data_block) == expect_data)
    plugin_names, data_names = dlg.names()
    check("%s: Save order keeps all found .d.txt" % pack,
          set(expect_data) <= set(data_names)
          and set(expect_plugin) <= set(plugin_names),
          str((plugin_names, data_names)))
    check("%s: open + Default order create nothing" % pack,
          tree_snapshot(root) == before,
          str(set(tree_snapshot(root)) - set(before)))
    dlg.destroy()


def main():
    rule_paths.Settings = StubSettings
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        root = tmp / "mlox"
        root.mkdir()
        StubSettings.root = root
        build_tree(root)

        ihv_plugin = rule_paths.ordered_names(root, "ihv-pack")
        ihv_data = rule_paths.ordered_data_names(root, "ihv-pack")
        scenario(root, "ihv-pack", ihv_plugin, ihv_data,
                 {"mlox_my_rules.txt", "mlox_data_path.d.txt"})

        ev_plugin = rule_paths.ordered_names(root, "ev-pack")
        ev_data = rule_paths.ordered_data_names(root, "ev-pack")
        scenario(root, "ev-pack", ev_plugin, ev_data, set())

        # Ghost pack: no dir on disk. The expected seed rows must show as
        # "not created" and nothing may be seeded from the read path.
        ghost_plugin = [n for n in rule_paths.DEFAULT_ORDER
                        if n != rule_paths.MY_RULES_NAME]
        ghost_plugin.append(rule_paths.MY_RULES_NAME)
        ghost_data = [rule_paths.DATA_FALLBACK_NAME]
        scenario(root, "ghost-pack", ghost_plugin, ghost_data, set())

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all order-dialog checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
