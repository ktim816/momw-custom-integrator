"""Final-model gate for the MLOX rule order dialog (brief 15).

Synthetic only: tempfile tree + stubbed Settings; live state never written.
Asserts the final layout and controls:
  * shared mlox_base.txt / mlox_user.txt always first, immovable, ungrouped;
  * one fold/unfold group per INSTALLED pack, only that pack's individual
    files inside; no packs installed -> flat base/user only;
  * headers = arrow + bold pack name (no counters), grey band on headers only,
    file rows one line with empty / not created states in the tooltip;
  * continuous numbering across the whole tab;
  * headers not selectable; Up/Down no-op + insensitive on base/user, headers
    and group boundaries; a move in group A never reorders group B;
  * fold hides members but orders() keeps the full per-pack partition and every
    glob-found mlox_*.d.txt; window size unchanged by fold;
  * open / Default order / fold create no file, dir or yml;
  * [NearEnd] from ANY individual plugin file (not just my_rules) lands in the
    absolute-end bucket, while base/user keep the standard bucket.

Red before the UI / NearEnd fixes (missing structure reported as FAIL, not a
crash), green after. Requires an X display (GTK). Run from the project root:
    python3 tools/check_order_dialog.py
"""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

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

from gui.screens import rule_order as ro  # noqa: E402
from gui.screens.rule_order import RuleOrderDialog  # noqa: E402
from gui.strike import StrikeCellRenderer  # noqa: E402
from momw_integrator import rule_paths  # noqa: E402
from momw_integrator.mlox_rules import parse_mlox_rules  # noqa: E402

C_NUM = getattr(ro, "C_NUM", 0)
C_NAME = getattr(ro, "C_NAME", 1)
C_HEADER = getattr(ro, "C_HEADER", 2)
C_PACK = getattr(ro, "C_PACK", 3)
C_BG = getattr(ro, "C_BG", 5)
C_TIP = getattr(ro, "C_TIP", 6)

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
    root = None
    data = {}

    def __getitem__(self, key):
        if key == "mlox_dir":
            return str(self.root)
        if key == "order_dir":
            return str(self.root / "order")
        return ""


class StubApp:
    def __init__(self, packs):
        self.win = Gtk.Window()
        self.packs = [SimpleNamespace(name=p, installed=True) for p in packs]

    def current_list(self):
        return self.packs[0].name if self.packs else ""


def build_tree(root):
    (root / "mlox_base.txt").write_text("[Order]\nbase.esp\n", encoding="utf-8")
    (root / "mlox_user.txt").write_text("[Order]\nuser.esp\n", encoding="utf-8")
    (root / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nRootLegacy.omwaddon\n", encoding="utf-8")
    ihv = root / "ihv-pack"
    ihv.mkdir()
    (ihv / "mlox_my_rules.txt").write_text("", encoding="utf-8")
    (ihv / "mlox_data_path.d.txt").write_text("", encoding="utf-8")
    ev = root / "ev-pack"
    ev.mkdir()
    (ev / "mlox_my_rules.txt").write_text(
        "[NearEnd]\nEVOnly.omwaddon\n", encoding="utf-8")
    (ev / "mlox_extra.txt").write_text(
        "[NearEnd]\nEVExtra.omwaddon\n", encoding="utf-8")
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
            tab = widget.get_tab_label(widget.get_nth_page(i))
            if tab is not None:
                yield from iter_labels(tab)
    if isinstance(widget, Gtk.Container):
        for c in widget.get_children():
            yield from iter_labels(c)


def iter_containers(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for c in widget.get_children():
            yield from iter_containers(c)


def tree_snapshot(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def is_header(row):
    try:
        return bool(row[C_HEADER])
    except (IndexError, TypeError):
        return False


def rows(block):
    return list(block.store)


def member_rows(block):
    return [r for r in rows(block) if not is_header(r)]


def header_rows(block):
    return [r for r in rows(block) if is_header(r)]


def open_dialog(packs):
    dlg = try_call(RuleOrderDialog, StubApp(packs))
    if dlg is not MISSING:
        pump()
    return dlg


def layout_checks(dlg, root, packs, expect_plugin, expect_data):
    texts = list(iter_labels(dlg))
    check("description states shared-first + per-pack subfolder",
          any("shared by all packs" in t and "subfolder" in t for t in texts))
    check("no folder footer lines",
          not any("Shared folder:" in t or "Order files:" in t for t in texts))
    nb = next((w for w in iter_containers(dlg) if isinstance(w, Gtk.Notebook)), None)
    if nb is None:
        check("notebook present", False)
        return
    tabs = [nb.get_tab_label(nb.get_nth_page(i)).get_text()
            for i in range(nb.get_n_pages())]
    tp = sum(len(v) for v in expect_plugin.values()) + 2
    td = sum(len(v) for v in expect_data.values())
    check("plugin counter = shared + all groups",
          any("(%d)" % tp in t and "Plugin" in t for t in tabs), str(tabs))
    check("data counter = all groups",
          any("(%d)" % td in t and "Data" in t for t in tabs), str(tabs))
    check("rule_paths.totals matches tab counters",
          rule_paths.totals(root, packs) == (tp, td),
          str(rule_paths.totals(root, packs)))

    for block, expect, kind in (
        (dlg.plugin_block, expect_plugin, "plugin"),
        (dlg.data_block, expect_data, "data"),
    ):
        mr = member_rows(block)
        hr = header_rows(block)
        if kind == "plugin":
            check("%s: base/user first and ungrouped" % kind,
                  [r[C_NAME] for r in mr[:2]] == ["mlox_base.txt", "mlox_user.txt"]
                  and all(r[C_PACK] == "" for r in mr[:2]),
                  str([r[C_NAME] for r in mr[:2]]))
            check("%s: numbering starts 1,2 at base/user" % kind,
                  [r[C_NUM] for r in mr[:2]] == ["1", "2"])
        titles = [r[C_NAME] for r in hr]
        check("%s: one header per installed pack, fixed order" % kind,
              titles == packs, str(titles))
        # continuous numbering across shared + groups
        nums = [r[C_NUM] for r in mr]
        check("%s: continuous numbering" % kind,
              nums == [str(i) for i in range(1, len(mr) + 1)], str(nums))
        # one-line file rows; band only on headers
        func = getattr(block, "_name_cell", None)
        col = getattr(block, "name_col", None)
        if callable(func) and col is not None:
            cell = col.get_cells()[0]
            check("%s: rule column is StrikeCellRenderer" % kind,
                  isinstance(cell, StrikeCellRenderer))
            if isinstance(cell, StrikeCellRenderer) and mr:
                func(col, cell, block.store, mr[0].iter, None)
                check("%s: file row is a single line" % kind,
                      len(cell.lines) == 1, str(cell.lines))
                check("%s: file row neutral background" % kind,
                      mr[0][C_BG] == "", mr[0][C_BG])
            if isinstance(cell, StrikeCellRenderer) and hr:
                func(col, cell, block.store, hr[0].iter, None)
                check("%s: header bold name + arrow, no count line" % kind,
                      cell.bold and cell.marker is not None
                      and len(cell.lines) == 1, str(cell.lines))
                check("%s: header carries grey band" % kind,
                      hr[0][C_BG] != "", hr[0][C_BG])
        # tooltip states
        tips = { (r[C_PACK], r[C_NAME]): r[C_TIP] for r in mr }
        for pack, names in expect.items():
            for n in names:
                path = root / pack / n
                tip = tips.get((pack, n), "")
                if not path.is_file():
                    check("%s %s/%s: tooltip not created" % (kind, pack, n),
                          "not created" in tip, tip)
                elif not path.read_text(encoding="utf-8").strip():
                    check("%s %s/%s: tooltip empty" % (kind, pack, n),
                          "empty" in tip, tip)


def control_checks(dlg, packs, expect_plugin, expect_data):
    for block, expect, kind in (
        (dlg.plugin_block, expect_plugin, "plugin"),
        (dlg.data_block, expect_data, "data"),
    ):
        groups = getattr(block, "groups", None)
        up = getattr(block, "up", None)
        down = getattr(block, "down", None)
        check("%s: group model + buttons exposed" % kind,
              groups is not None and up is not None and down is not None)
        if groups is None or up is None:
            continue
        check("%s: partition matches resolve" % kind,
              dict(groups) == expect, str(dict(groups)))

        # header not selectable
        hr = header_rows(block)
        if hr:
            block.tree.get_selection().select_path(hr[0].path)
            model, it = block.tree.get_selection().get_selected()
            sel_header = it is not None and bool(model.get_value(it, C_HEADER))
            check("%s: header not selectable" % kind, not sel_header)
            check("%s: Up/Down insensitive on header" % kind,
                  not up.get_sensitive() and not down.get_sensitive())

        # base/user reorder among themselves only, never into groups
        if kind == "plugin":
            shared_live = getattr(block, "shared", None)
            check("%s: shared model exposed" % kind, shared_live is not None)
            if shared_live is not None and len(shared_live) == 2:
                shared = list(shared_live)
                _select(block, "", shared[0])
                check("%s: Up insensitive on first shared" % kind,
                      not up.get_sensitive())
                check("%s: Down sensitive on first shared" % kind,
                      down.get_sensitive())
                before_groups = dict(groups)
                block.move(1)
                check("%s: shared swap reorders base/user" % kind,
                      block.shared == [shared[1], shared[0]], str(block.shared))
                check("%s: shared swap leaves groups" % kind,
                      dict(groups) == before_groups)
                _select(block, "", block.shared[0])
                block.move(1)
                check("%s: shared swap back" % kind,
                      block.shared == shared, str(block.shared))
                _select(block, "", shared[1])
                check("%s: Down insensitive on last shared" % kind,
                      not down.get_sensitive())
                check("%s: base/user stay before groups" % kind,
                      [r[C_NAME] for r in member_rows(block)[:2]] == block.shared)

        # boundary no-op + cross-group independence
        for pack in packs:
            members = groups.get(pack, [])
            if not members:
                continue
            sel = _select(block, pack, members[0])
            check("%s %s: Up insensitive on first" % (kind, pack),
                  not up.get_sensitive())
            before = dict(groups)
            block.move(-1)
            check("%s %s: Up at start no-op" % (kind, pack),
                  dict(groups) == before)
            _select(block, pack, members[-1])
            check("%s %s: Down insensitive on last" % (kind, pack),
                  not down.get_sensitive())
            before = dict(groups)
            block.move(1)
            check("%s %s: Down at end no-op" % (kind, pack),
                  dict(groups) == before)
        if len(packs) >= 2 and len(groups.get(packs[1], [])) >= 2:
            a, b = packs[0], packs[1]
            other_before = list(groups[a])
            _select(block, b, groups[b][1])
            block.move(-1)
            check("%s: move in %s leaves %s order" % (kind, b, a),
                  groups[a] == other_before, str(groups[a]))
            model, it = block.tree.get_selection().get_selected()
            check("%s: selection follows moved row" % kind,
                  it is not None and model.get_value(it, C_NAME) == groups[b][0])
        block.reset()
        check("%s: reset keeps partition" % kind,
              set(groups) == set(expect)
              and all(set(groups[p]) == set(expect[p]) for p in expect))

        # fold hides members, orders() keeps partition, window size stable
        collapsed = getattr(block, "collapsed", None)
        render = getattr(block, "render", None)
        if collapsed is not None and callable(render) and packs:
            size_before = dlg.get_size()
            before = {p: list(n) for p, n in groups.items()}
            collapsed.add(packs[0])
            render()
            pump()
            check("%s: fold hides group members" % kind,
                  not any(r[C_PACK] == packs[0] for r in member_rows(block)))
            check("%s: fold keeps orders partition" % kind,
                  dict(groups) == before)
            check("%s: fold does not resize window" % kind,
                  dlg.get_size() == size_before,
                  "%s != %s" % (dlg.get_size(), size_before))
            collapsed.discard(packs[0])
            render()
            pump()


def _select(block, pack, name):
    for r in rows(block):
        if not is_header(r) and r[C_PACK] == pack and r[C_NAME] == name:
            block.tree.get_selection().select_path(r.path)
            return True
    return False


def near_end_checks(root):
    files = rule_paths.plugin_rule_files(root, "ev-pack")
    _blocks, standard, mine = parse_mlox_rules(files)
    check("NearEnd from individual mlox_extra.txt is absolute end",
          "EVExtra.omwaddon" in mine, str((standard, mine)))
    check("NearEnd from my_rules still absolute end",
          "EVOnly.omwaddon" in mine)
    base_files = [root / "mlox_base.txt", root / "mlox_user.txt"]
    (root / "mlox_base.txt").write_text(
        "[NearEnd]\nBaseTail.esp\n", encoding="utf-8")
    _b, std2, mine2 = parse_mlox_rules(base_files)
    check("base/user NearEnd stays standard",
          "BaseTail.esp" in std2 and "BaseTail.esp" not in mine2,
          str((std2, mine2)))


def scenario(root, packs, expect_plugin, expect_data):
    print("=== packs=%s" % packs)
    before = tree_snapshot(root)
    dlg = open_dialog(packs)
    check("dialog opens", dlg is not MISSING)
    if dlg is MISSING:
        return
    layout_checks(dlg, root, packs, expect_plugin, expect_data)
    control_checks(dlg, packs, expect_plugin, expect_data)
    dlg.plugin_block.reset()
    dlg.data_block.reset()
    shared, pg, dg = dlg.orders()
    check("Save order exposes shared order",
          shared == ["mlox_base.txt", "mlox_user.txt"] or packs == [], str(shared))
    check("Save order keeps all glob .d.txt",
          all(set(expect_data[p]) <= set(dg.get(p, [])) for p in expect_data),
          str(dg))
    check("open + reset + fold create nothing",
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
        packs = ["ihv-pack", "ev-pack"]
        expect_plugin = {
            "ihv-pack": ["mlox_my_rules.txt"],
            "ev-pack": ["mlox_my_rules.txt", "mlox_extra.txt"],
        }
        expect_data = {
            "ihv-pack": ["mlox_data_path.d.txt"],
            "ev-pack": ["mlox_data_path.d.txt", "mlox_extra.d.txt"],
        }
        scenario(root, packs, expect_plugin, expect_data)
        scenario(root, [], {}, {})
        near_end_checks(root)
    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all order-dialog checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
