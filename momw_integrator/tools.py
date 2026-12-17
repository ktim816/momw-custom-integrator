"""Resolve MOMW tool binaries strictly inside the selected tools pack.

No PATH fallback on purpose: the user picked a specific tools pack on step 1,
and every executable must come from it. The resolved directories are also
prepended to the subprocess PATH so momw-configurator finds umo & friends
in the same pack instead of a globally installed copy.
"""

import os
import platform
from pathlib import Path

TOOL_NAMES = {
    "configurator": (
        "momw-configurator",
        "momw-configurator-linux-amd64",
        "momw-configurator-linux",
        "momw-configurator-linux-arm64",
    ),
    "umo": ("umo", "umo-linux-amd64", "umo-linux", "umo-linux-arm64"),
    "validator": (
        "openmw-validator",
        "openmw-validator-linux-amd64",
        "openmw-validator-linux",
        "openmw-validator-linux-arm64",
    ),
    "delta_plugin": ("delta_plugin", "delta-plugin", "delta_plugin-linux-amd64"),
    "gocoverify": ("gocoverify", "gocoverify-linux-amd64", "gocoverify-linux-arm64"),
    "iniimporter": ("openmw-iniimporter", "iniimporter"),
    "navmeshtool": ("openmw-navmeshtool", "navmeshtool"),
    "lumenaire": ("lumenaire", "lumenaire-linux-amd64", "lumenaire-linux-arm64"),
}

_ARCH_BY_MACHINE = {"x86_64": "amd64", "aarch64": "arm64"}


def ranked_candidates(names):
    """Candidate order for this host: the native arch first, generic slots fixed.

    Only arch-tagged names trade places; a generic name keeps its position,
    so "umo" still beats any "umo-linux-*" variant. Unknown machines keep
    the base order untouched.
    """
    prefer = _ARCH_BY_MACHINE.get(platform.machine().lower())
    if not prefer:
        return tuple(names)
    other = "arm64" if prefer == "amd64" else "amd64"

    def rank(name):
        if name.endswith("-" + prefer):
            return 0
        if name.endswith("-" + other):
            return 1
        return None

    queue = iter(sorted((n for n in names if rank(n) is not None), key=rank))
    return tuple(next(queue) if rank(n) is not None else n for n in names)


# CLI flags of momw-configurator that accept an explicit executable path.
EXE_FLAGS = {
    "validator": "--validator-exe",
    "delta_plugin": "--delta-plugin-exe",
    "gocoverify": "--gocoverify-exe",
    "iniimporter": "--iniimporter-exe",
    "navmeshtool": "--navmeshtool-exe",
    "lumenaire": "--lumenaire-exe",
}

LABELS = {
    "configurator": "momw-configurator",
    "umo": "umo",
    "validator": "openmw-validator",
    "delta_plugin": "delta_plugin",
    "gocoverify": "gocoverify",
    "iniimporter": "openmw-iniimporter",
    "navmeshtool": "openmw-navmeshtool",
    "lumenaire": "lumenaire",
}

MAX_DEPTH = 4

_VERSION_ALIASES = {
    "momw tools pack": "pack",
    "momw configurator": "configurator",
}


def pack_versions(root):
    """Tool versions from the pack's version.txt; offline, {} when absent."""
    if not root:
        return {}
    try:
        text = (Path(root) / "version.txt").read_text("utf-8")
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        label, sep, value = line.partition("version:")
        if not sep:
            continue
        label = " ".join(label.split()).lower()
        value = value.strip()
        if label and value:
            out[_VERSION_ALIASES.get(label, label)] = value
    return out


class ToolSet:
    def __init__(self, root):
        self.root = Path(root) if root else None
        self.paths = {}
        self.not_executable = {}
        self.dirs = []
        self.scan()

    def scan(self):
        self.paths = {}
        self.not_executable = {}
        self.dirs = []
        if not self.root or not self.root.is_dir():
            return
        wanted = {}
        for key, names in TOOL_NAMES.items():
            for rank, name in enumerate(ranked_candidates(names)):
                wanted.setdefault(name.lower(), (key, rank))

        # Best rank wins, not first found: os.walk order is filesystem-dependent.
        best = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            depth = len(Path(dirpath).relative_to(self.root).parts)
            if depth >= MAX_DEPTH:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                hit = wanted.get(fn.lower())
                if not hit:
                    continue
                key, rank = hit
                full = Path(dirpath) / fn
                if os.access(full, os.X_OK):
                    if key not in best or rank < best[key]:
                        best[key] = rank
                        self.paths[key] = str(full)
                        if dirpath not in self.dirs:
                            self.dirs.append(dirpath)
                else:
                    self.not_executable.setdefault(key, str(full))

        for cand in (self.root, self.root / "bin"):
            if cand.is_dir() and str(cand) not in self.dirs:
                self.dirs.insert(0, str(cand))

    def get(self, key):
        return self.paths.get(key, "")

    def env_path(self):
        return os.pathsep.join(self.dirs)

    def summary(self):
        lines = []
        for key, label in LABELS.items():
            found = self.get(key)
            if found:
                lines.append(label + ": " + found)
            elif key in self.not_executable:
                lines.append(
                    label
                    + ": found but NOT executable -> chmod +x "
                    + self.not_executable[key]
                )
            else:
                lines.append(label + ": not in this pack")
        return "\n".join(lines)
