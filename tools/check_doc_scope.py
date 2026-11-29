"""Read-only pack-scope gate for TOML document readers (brief 14).

Synthetic document with two packs, A and B: every pack-scoped reader is called
for B and must return no A data. Readers whose pre-fix signature lacks the
list_name argument are called the legacy way (TypeError caught), so the red leg
fails on the contamination assertion itself, never on a signature error.

Also scans runtime call sites: load_replace_map / pairs_from_doc / read_removed
must pass the pack argument explicitly; a forgotten argument is the brief-12
defect class (silent contamination).

Run from the project root:
    python3 tools/check_doc_scope.py
"""

import ast
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "app.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import customizations, replacements  # noqa: E402
from momw_integrator.disabled import read_removed  # noqa: E402
from momw_integrator.preflight import content_inserts  # noqa: E402

FAILURES = []


def check(label, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    line = f"{status}: {label}"
    if detail and not ok:
        line += f" ({detail})"
    print(line)
    if not ok:
        FAILURES.append(label)


SYNTHETIC = """\
[[Customizations]]
listName = "pack-a"
removeData = ["a/only-data"]
removeContent = ["a-only.esp"]

[[Customizations.replace]]
source = "a/source.esp"
dest = "a/dest.esp"

[[Customizations.insert]]
insert = "a-insert.esp"
after = "anchor.esp"

[[Customizations]]
listName = "pack-b"
removeData = ["b/only-data"]
removeContent = ["b-only.esp"]

[[Customizations.replace]]
source = "b/source.esp"
dest = "b/dest.esp"

[[Customizations.insert]]
insert = "b-insert.esp"
after = "anchor.esp"
"""


def scoped(fn, *args):
    """Call with the pack argument; a pre-fix signature raises TypeError and
    the legacy unscoped call runs instead, exposing the leak to the assertion."""
    try:
        return fn(*args, "pack-b")
    except TypeError:
        return fn(*args)


def doc_cases():
    doc = tomllib.loads(SYNTHETIC)
    with tempfile.TemporaryDirectory() as tmp:
        toml_path = Path(tmp) / "customizations.toml"
        toml_path.write_text(SYNTHETIC, encoding="utf-8")
        saved = customizations.TOML_PATH
        customizations.TOML_PATH = toml_path
        try:
            rmap = scoped(customizations.load_replace_map)
            leaked = sorted(
                f"{dest} <- {src}" for dest, src in rmap.items()
                if "a/dest.esp" in dest or src == "a/source.esp"
            )
            check("load_replace_map for B has no A replace",
                  not leaked, "; ".join(leaked))

            pairs = scoped(replacements.pairs_from_doc, doc)
            leaked = [f"{s} -> {d}" for s, d in pairs
                      if s.startswith("a/") or d.startswith("a/")]
            check("pairs_from_doc for B has no A pairs",
                  not leaked, "; ".join(leaked))

            removed = read_removed(str(toml_path), "pack-b")
            check("read_removed for B has no A removals",
                  not removed.data_hit("a/only-data")
                  and not removed.plugin_hit("a-only.esp"))

            rd, rc, _rg, _rf = customizations.collect_removes(doc, "pack-b")
            check("collect_removes for B has no A removals",
                  "a/only-data" not in rd and "a-only.esp" not in rc)

            grouped = content_inserts(doc, "pack-b")
            leaked = [name for items in grouped.values() for name in items
                      if name == "a-insert.esp"]
            check("content_inserts for B has no A inserts", not leaked)
        finally:
            customizations.TOML_PATH = saved


ARITY = {"load_replace_map": 1, "pairs_from_doc": 2, "read_removed": 2}


def call_site_cases():
    for sub in ("momw_integrator", "gui"):
        for path in sorted((ROOT / sub).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (
                    fn.attr if isinstance(fn, ast.Attribute) else "")
                need = ARITY.get(name)
                if need is None:
                    continue
                got = len(node.args) + sum(
                    1 for kw in node.keywords if kw.arg in ("list_name", "pack"))
                rel = path.relative_to(ROOT)
                check(f"{rel}:{node.lineno} {name} passes the pack",
                      got >= need, f"{got} arg(s), needs {need}")


def main():
    doc_cases()
    call_site_cases()
    if FAILURES:
        print(f"\n{len(FAILURES)} failure(s)")
        return 1
    print("\nall pack-scope checks green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
