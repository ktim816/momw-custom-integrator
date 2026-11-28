"""Read-only MRU pack-order regression gate (Goal: goals/07-pack-card-order.md).

Must FAIL before the fix (discovery.mru_order / Settings.mark_built absent)
and PASS after. Never writes settings.json or any other user state: the
mark_built writer is exercised on an in-memory Settings with a stubbed save(),
and the GUI wiring is checked by AST, not by importing GTK.

Run from the project root:
    python3 tools/check_pack_order.py
"""

import ast
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "momw_integrator" / "settings.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import discovery
from momw_integrator.settings import Settings

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def make(*names):
    return [types.SimpleNamespace(name=n) for n in names]


def names(packs):
    return [p.name for p in packs]


def order_semantics():
    print("=== discovery.mru_order semantics (synthetic packs)")
    if not callable(getattr(discovery, "mru_order", None)):
        check("discovery.mru_order exists", False)
        return
    base = make("alpha", "bravo", "charlie", "delta", "echo")
    catalog = names(base)
    cases = [
        ("no stamps keeps catalog order", {}, catalog),
        ("None stamps keeps catalog order", None, catalog),
        (
            "one build moves that pack to front",
            {"charlie": 100.0},
            ["charlie", "alpha", "bravo", "delta", "echo"],
        ),
        (
            "second build: newest first, previous second, rest stable",
            {"charlie": 100.0, "bravo": 200.0},
            ["bravo", "charlie", "alpha", "delta", "echo"],
        ),
        (
            "epoch decides, not dict insertion order",
            {"bravo": 200.0, "charlie": 100.0},
            ["bravo", "charlie", "alpha", "delta", "echo"],
        ),
        (
            "equal stamps stay in catalog order (stable)",
            {"delta": 50.0, "alpha": 50.0},
            ["alpha", "delta", "bravo", "charlie", "echo"],
        ),
    ]
    for label, stamps, want in cases:
        got = names(discovery.mru_order(base, stamps))
        check(label, got == want)
        check(label + " (no pack lost)", sorted(got) == sorted(catalog))
    check("input list not mutated", names(base) == catalog)


def writer_semantics():
    print("\n=== Settings.mark_built (in-memory, save stubbed, no disk writes)")
    if not callable(getattr(Settings, "mark_built", None)):
        check("Settings.mark_built exists", False)
        return
    s = Settings.__new__(Settings)
    s.data = {}
    saved = []
    s.save = lambda: saved.append(1)
    s.mark_built("alpha")
    stamp = s.data.get("last_built", {}).get("alpha")
    check("writes a positive epoch float", isinstance(stamp, float) and stamp > 0)
    check("persists via save()", len(saved) == 1)
    s.mark_built("")
    check("empty pack is a no-op", len(saved) == 1 and "" not in s.data["last_built"])
    s.mark_built("bravo")
    check(
        "second pack added, first kept",
        set(s.data["last_built"]) == {"alpha", "bravo"},
    )
    check(
        "rebuild does not lower the stamp",
        s.data["last_built"]["bravo"] >= stamp,
    )


def func_def(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def calls_named(node, attr):
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr == attr:
                return True
            if isinstance(f, ast.Name) and f.id == attr:
                return True
    return False


def wiring():
    print("\n=== wiring (AST, read-only)")
    settings_src = (ROOT / "momw_integrator" / "settings.py").read_text("utf-8")
    init = func_def(ast.parse(settings_src), "__init__")
    has_default = False
    if init is not None:
        for node in ast.walk(init):
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if (
                        isinstance(k, ast.Constant)
                        and k.value == "last_built"
                        and isinstance(v, ast.Dict)
                    ):
                        has_default = True
    check("settings defaults carry last_built {}", has_default)

    app_src = (ROOT / "gui" / "app.py").read_text("utf-8")
    after = func_def(ast.parse(app_src), "_after_rebuild")
    check(
        "app._after_rebuild records the build (single success point)",
        after is not None and calls_named(after, "mark_built"),
    )

    packs_src = (ROOT / "gui" / "screens" / "packs.py").read_text("utf-8")
    populate = func_def(ast.parse(packs_src), "populate")
    check(
        "packs.populate derives order via mru_order",
        populate is not None and calls_named(populate, "mru_order"),
    )

    session_src = (ROOT / "momw_integrator" / "session.py").read_text("utf-8")
    select = func_def(ast.parse(session_src), "select")
    check(
        "PackSession.select never touches last_built (selection != promotion)",
        select is not None
        and "last_built" not in ast.get_source_segment(session_src, select),
    )


def main():
    order_semantics()
    writer_semantics()
    wiring()
    print("\n%s" % ("ALL PASS" if not FAILURES else "FAILED: %d" % len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
