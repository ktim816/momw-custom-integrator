"""Which base entries the customization file switches off.

The dry-run merges openmw.cfg with the insert blocks, so a folder listed in
removeData still shows up in the merged order even though momw-configurator drops
it when writing. These helpers let the preview label such rows DISABLED rather
than present them as active.
"""

import tomllib
from pathlib import Path

DATA_KEYS = ("removeData", "remove_data")
PLUGIN_KEYS = ("removeContent", "remove_content")


def _norm(text):
    """Compare paths the same way regardless of separator or trailing slash."""
    return str(text or "").replace("\\", "/").strip().strip("/")


def _collect(node, keys, out):
    """Walk nested tables so the keys are found wherever they are placed."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in keys and isinstance(value, (list, tuple)):
                out.update(v for v in value if isinstance(v, str))
            elif isinstance(value, dict):
                _collect(value, keys, out)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, dict):
                        _collect(item, keys, out)


class Removed:
    """Prepared removal sets, so per-row checks stay cheap."""

    def __init__(self, data=(), plugins=()):
        self.data = tuple(sorted({_norm(d).casefold() for d in data if _norm(d)}))
        self.plugins = frozenset(_norm(p).casefold() for p in plugins if _norm(p))

    def __bool__(self):
        return bool(self.data or self.plugins)

    def data_hit(self, entry):
        """True for a removed folder and for anything inside it.

        Matching happens on path boundaries: removing ProperlySmoothedMeshes
        covers 00 Core beneath it, but never a sibling such as
        ProperlySmoothedMeshesExtra.
        """
        target = _norm(entry).casefold()
        if not target:
            return False
        for base in self.data:
            if target == base or target.startswith(base + "/"):
                return True
        return False

    def plugin_hit(self, name):
        target = _norm(name).casefold()
        return bool(target) and target in self.plugins

    def without_plugins(self, names):
        """A copy with these plugin names lifted out of the disabled set.

        Managed relocation entries (brief 85) are not owner disables: the
        OFF labeling subtracts them while the data set stays untouched.
        """
        drop = {_norm(n).casefold() for n in names}
        return Removed(self.data, self.plugins - drop)


def read_removed(toml_path, list_name=None, doc=None):
    """Removed sets from one pack's block; empty when it cannot be read.

    With list_name only that [[Customizations]] block is read, so another pack's
    removeData cannot mark this pack's paths absent. Without it, all blocks (legacy).
    doc, when given, is the caller's already-parsed content of toml_path (one
    read per run); an empty doc yields empty sets, exactly like a failed read.
    """
    data, plugins = set(), set()
    if doc is None:
        path = Path(toml_path) if toml_path else None
        if path is None or not path.is_file():
            return Removed()
        try:
            with path.open("rb") as handle:
                doc = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError, ValueError):
            return Removed()
    blocks = doc.get("Customizations") or []
    if list_name:
        blocks = [
            b for b in blocks if isinstance(b, dict) and b.get("listName") == list_name
        ]
    for block in blocks:
        _collect(block, DATA_KEYS, data)
        _collect(block, PLUGIN_KEYS, plugins)
    return Removed(data, plugins)
