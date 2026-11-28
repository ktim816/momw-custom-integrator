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

from momw_integrator.display_tree import build_display_tree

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


def main():
    variants()
    numbered()
    overlays()
    base_split()
    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all display-tree checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
