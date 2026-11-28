"""Read-only display-tree regression gate for variant subfolders.

Must FAIL before the fix (build_display_tree counts direct options from the
raw tail, so a name-repeating wrapper masks the real choices below it) and
PASS after. Synthetic paths only; never reads or writes user state.
Case-distinct directories are not covered: node keys are normalized
system-wide (rule matching), so they merge by design.

Run from the project root:
    python3 tools/check_display_tree.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "momw_integrator" / "display_tree.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import display_tree, pending
from momw_integrator.display_tree import build_display_tree, flatten

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def mod_root(paths, root="/mods", custom=True):
    tree = build_display_tree(paths, root, custom=custom)
    roots = [n for n in tree.children.values() if n.is_root]
    return roots[0] if len(roots) == 1 else None


def labels(node):
    return {n.label for n in node.children.values()} if node else set()


def variants():
    print("=== name-repeating wrapper with real variants")
    base = "/mods/custom/umo/Mod/Mod"
    node = mod_root([base + "/Light Armor/Data Files",
                     base + "/Medium Armor/Data Files"])
    check("root is the mod folder", node is not None and node.label == "Mod")
    check("both variants visible as children",
          labels(node) == {"Light Armor", "Medium Armor"})
    check("variant rows point at their Data Files",
          node is not None and bool(node.children)
          and all(n.real.endswith("Data Files") for n in node.children.values()))
    node = mod_root([base + "/Light Armor/Data Files"])
    check("single variant still collapses", node is not None and not node.children)


def numbered():
    print("=== numbered options and shared wrappers")
    base = "/mods/custom/umo/Mod"
    node = mod_root([base + "/00 Core/Data Files", base + "/01 Optional/Data Files"])
    check("numbered options stay", labels(node) == {"00 Core", "01 Optional"})
    node = mod_root([base + "/Wrapper/00 Core", base + "/Wrapper/01 Opt"])
    check("shared wrapper hidden, numbered children stay",
          labels(node) == {"00 Core", "01 Opt"})


def overlays():
    print("=== data-root mods and overlays")
    base = "/mods/custom/umo/Mod"
    node = mod_root([base + "/Data Files", base + "/00 Core"])
    check("Data Files beside 00 Core keeps the option", labels(node) == {"00 Core"})
    node = mod_root([base, base + "/HD"])
    check("overlay child stays on a data-root mod", labels(node) == {"HD"})
    node = mod_root([base + "/Data Files"])
    check("plain mod collapses to one row", node is not None and not node.children)


def base_split():
    print("=== base pack split with name-repeating wrapper")
    node = mod_root(["/mods/Pack/Mod/Mod/Light Armor/Data Files",
                     "/mods/Pack/Mod/Mod/Medium Armor/Data Files"],
                    custom=False)
    check("base root is the mod folder", node is not None and node.label == "Mod")
    check("base variants visible as children",
          labels(node) == {"Light Armor", "Medium Armor"})


def pending_target():
    print("=== pending Target mirrors the tree")
    base = "/mods/custom/umo/Mod/Mod"
    paths = [base + "/Light Armor/Data Files", base + "/Medium Armor/Data Files"]
    nodes = flatten(build_display_tree(paths, "/mods", custom=True))
    chain = getattr(display_tree, "label_chain", None)
    child = next(n for n in nodes if n.label == "Light Armor")
    check("label_chain of variant child",
          callable(chain) and chain(child) == "Mod/Light Armor")
    lone = flatten(build_display_tree(paths[:1], "/mods", custom=True))
    check("label_chain of collapsed root",
          callable(chain) and chain(lone[0]) == "Mod")
    check("short_custom keeps the middle",
          pending.short_custom(paths[0]) == "Mod/Light Armor")
    check("short_base keeps the middle",
          pending.short_base("Architecture/Mod/Mod/Light Armor/Data Files",
                             {"architecture"}) == "Mod/Light Armor")
    check("short_custom plain mod",
          pending.short_custom("/mods/custom/umo/Mod/Data Files") == "Mod")
    by_path = {}
    for n in nodes:
        for p in n.paths:
            by_path[p] = n
    edits = pending.PendingEdits.__new__(pending.PendingEdits)
    edits.edits = {k: {"add": [], "drop": []} for k in pending.KINDS}
    edits.edits["custom_paths"]["add"] = [paths[0]]

    def resolve(kind, value):
        node = by_path.get(value)
        return chain(node) if callable(chain) and node is not None else None

    try:
        rows = edits.rows(resolve=resolve)
        ok = bool(rows) and rows[0][0] == "Mod/Light Armor"
    except TypeError:
        ok = False
    check("rows accept resolve and mirror the tree", ok)
    check("rows fallback keeps the middle",
          edits.rows()[0][0] == "Mod/Light Armor")


def main():
    variants()
    numbered()
    overlays()
    base_split()
    pending_target()
    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all display-tree checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
