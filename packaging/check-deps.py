"""Check that every runtime dependency is declared in the .deb Depends field.

Launching the app on the developer machine proves nothing: everything is already
installed there. This maps each non-stdlib import to the Debian package that owns
it and fails when that package is not declared.

    python3 packaging/check-deps.py
"""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = {"gui", "momw_integrator", "_paths"}

# Dependencies no import scan can find. Each is required at runtime.
MANUAL = {
    "python3-gi-cairo": "GTK hands cairo contexts to Python (do_render); never imported by name",
    "gir1.2-gtk-3.0": "Gdk/Gtk typelibs via gi.require_version",
    "gir1.2-pango-1.0": "Pango/PangoCairo typelibs via gi.require_version",
    "gir1.2-gtksource-3.0": "GtkSource typelib via gi.require_version (TOML preview editor)",
    "libglib2.0-bin": "gio trash, used by commands.remove_command",
}


def imported_modules():
    found = set()
    for folder in ("gui", "momw_integrator"):
        for path in (ROOT / folder).rglob("*.py"):
            for line in path.read_text(encoding="utf-8").splitlines():
                hit = re.match(r"\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", line)
                if hit:
                    found.add(hit.group(1))
    return found - set(sys.stdlib_module_names) - LOCAL


def declared_depends():
    text = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    lines = text.splitlines()
    at = next((i for i, l in enumerate(lines) if l.startswith("Depends:")), None)
    if at is None:
        raise SystemExit("no Depends field in build-deb.sh")
    value = lines[at][len("Depends:") :]
    for line in lines[at + 1 :]:
        if not line.startswith(" "):
            break
        value += line
    return {
        re.sub(r"\(.*?\)", "", part).strip()
        for part in value.split(",")
        if part.strip()
    }


def owning_package(module):
    spec = importlib.util.find_spec(module)
    origin = getattr(spec, "origin", None) if spec else None
    if not origin or not Path(origin).exists():
        return None, "cannot resolve module file"
    run = subprocess.run(["dpkg", "-S", origin], capture_output=True, text=True)
    if run.returncode != 0:
        return None, "not owned by any Debian package (pip install?)"
    return run.stdout.split(":", 1)[0].strip(), origin


def main():
    depends = declared_depends()
    problems = []
    print("imported runtime modules:")
    for module in sorted(imported_modules()):
        package, detail = owning_package(module)
        if package is None:
            print("  %-10s UNKNOWN  %s" % (module, detail))
            problems.append(module)
            continue
        covered = package in depends
        print(
            "  %-10s %-22s %s" % (module, package, "ok" if covered else "NOT DECLARED")
        )
        if not covered:
            problems.append(package)
    print("dependencies no import scan can find:")
    for package, why in sorted(MANUAL.items()):
        covered = package in depends
        print("  %-22s %s  (%s)" % (package, "ok" if covered else "NOT DECLARED", why))
        if not covered:
            problems.append(package)
    if problems:
        print("\nundeclared:", ", ".join(sorted(set(problems))))
        return 1
    print("\nall runtime dependencies declared")
    return 0


if __name__ == "__main__":
    sys.exit(main())
