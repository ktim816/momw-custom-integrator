"""Session-scoped edits to base blacklists and custom enable state.

Staging persists per pack under packs/<pack>/pending.json: one pack's flush or
clear never touches another pack's slot, so unapplied edits survive a pack
switch. The legacy single-slot pending.json migrates once into its pack's file.

For every kind, "add" means "put into the disabled set" and "drop" means "take
out of it". removeData is prefix-based, so enabling a folder must drop the
on-disk rules that actually cover it - they are usually shorter than the node's
own relative path (rule 'ExpansionDelay' covers 'Gameplay/ExpansionDelay').

Every staged edit reads the same way: Enabled -> Disabled or Disabled -> Enabled.
The Kind column says whether the target is a Path or a Plugin, so Target can drop
the category. Presentation mirrors the display tree's visible folder chain; the
compact fallback drops transparent leaves and repeated wrappers.
Each row also carries its (kind, action) identity, so a single staged change can
be forgotten without touching the others or the files on disk.

The generated kind (brief 85) is the exception to the disable arithmetic: add
marks a base plugin GENERATED, drop unmarks it, and the row reads Active <->
Generated. stage_generated owns it; set_many never sees it.
"""

import json
from pathlib import Path

from . import pack_store
from .atomic import atomic_write_text
from .config import APP_STATE_DIR

PENDING_FILE = APP_STATE_DIR / "pending.json"  # legacy single slot, migrated once
from .display_tree import TRANSPARENT
from .text import norm_key, normalize_path_part

KINDS = ("remove_data", "remove_content", "custom_paths", "custom_plugins",
         "generated")
PREFIX_KINDS = ("remove_data",)
PATH_KINDS = ("remove_data", "custom_paths")
ACTIONS = ("add", "drop")
# Exact-name kinds: case-variant files are distinct content files on disk.
EXACT_KINDS = ("custom_plugins", "generated")


def _key(kind, value):
    """Matching key for a staged value.

    custom_plugins and generated are exact file names: on a case-sensitive
    filesystem two casings are distinct content files and must stage
    independently (the disk off-set is already exact). Every other kind keeps
    the normalized key so removeData path coverage and case/separator variants
    still match.
    """
    return value if kind in EXACT_KINDS else norm_key(value)


def _compact(parts):
    """Visible folder chain: transparent leaves and repeated wrappers removed."""
    if not parts:
        return ""
    kept = []
    for part in parts:
        norm = normalize_path_part(part)
        if norm in TRANSPARENT:
            continue
        if kept and norm == normalize_path_part(kept[-1]):
            continue
        kept.append(part)
    return "/".join(kept) or parts[-1]


def short_custom(path):
    """Everything after custom/umo/ or custom/, collapsed to folder/leaf."""
    parts = Path(str(path)).parts
    for marker in ("umo", "custom"):
        if marker in parts:
            index = parts.index(marker)
            rest = list(parts[index + 1 :])
            if rest:
                return _compact(rest)
    return Path(str(path)).name


def short_base(value, categories=None):
    """Drop the leading category, then collapse to mod folder/leaf."""
    parts = [p for p in str(value).replace("\\", "/").split("/") if p]
    if not parts:
        return str(value)
    if len(parts) > 1 and (categories is None or parts[0].lower() in categories):
        parts = parts[1:]
    return _compact(parts)


def covering(kind, value, disabled_now):
    """On-disk entries responsible for this value being disabled."""
    if kind not in PREFIX_KINDS:
        k = _key(kind, value)
        return [x for x in disabled_now if _key(kind, x) == k]
    nk = norm_key(value)
    out = []
    for rule in disabled_now:
        nr = norm_key(rule)
        if not nr:
            continue
        if nk == nr or nk.endswith("/" + nr) or nr.startswith(nk + "/"):
            out.append(rule)
    return out


class PendingEdits:
    def __init__(self, pack):
        self.pack = pack or ""
        self.edits = {k: {"add": [], "drop": []} for k in KINDS}
        self.load()

    def _file(self):
        """Per-pack slot; the empty selection keeps the legacy shared file."""
        if not self.pack:
            return PENDING_FILE
        return pack_store.pack_path(self.pack, "pending")

    def _read(self):
        path = self._file()
        if path.is_file():
            try:
                return json.loads(path.read_text("utf-8"))
            except (OSError, ValueError):
                return {}
        if self.pack and PENDING_FILE.is_file():
            try:
                raw = json.loads(PENDING_FILE.read_text("utf-8"))
            except (OSError, ValueError):
                return {}
            if raw.get("pack") == self.pack:
                self._migrate(raw)
                return raw
        return {}

    def _migrate(self, raw):
        """One-time move of the legacy single slot into this pack's file.

        A legacy payload owned by another pack is left alone: that pack's
        PendingEdits migrates it when it loads.
        """
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(raw, indent=2))
        try:
            PENDING_FILE.unlink()
        except OSError:
            pass

    def load(self):
        raw = self._read()
        if raw.get("pack") != self.pack:
            return
        for kind in KINDS:
            block = raw.get(kind) or {}
            self.edits[kind] = {
                "add": list(block.get("add") or []),
                "drop": list(block.get("drop") or []),
            }

    def flush(self):
        """Write only this pack's staged edits; the scan cache is untouched.

        An empty stage removes this pack's file alone, so a toggle never
        rewrites state.json and a clear never drops another pack's staging.
        """
        path = self._file()
        if self.is_empty():
            try:
                path.unlink()
            except OSError:
                pass
            return
        payload = {"pack": self.pack}
        payload.update(self.edits)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(payload, indent=2))

    def clear(self):
        self.edits = {k: {"add": [], "drop": []} for k in KINDS}
        self.flush()

    def is_empty(self):
        return not any(self.edits[k]["add"] or self.edits[k]["drop"] for k in KINDS)

    def count(self):
        return sum(
            len(self.edits[k]["add"]) + len(self.edits[k]["drop"]) for k in KINDS
        )

    def staged_keys(self, kind):
        """Matching keys (see _key) of every value carrying a staged edit."""
        block = self.edits.get(kind) or {"add": [], "drop": []}
        return {_key(kind, v) for v in list(block["add"]) + list(block["drop"])}

    def set_many(self, kind, values, enable, disabled_now, persist=True):
        """Stage a batch. One disk write for the whole batch, not per row."""
        if kind not in KINDS:
            return
        add, drop = self.edits[kind]["add"], self.edits[kind]["drop"]
        for value in values:
            targets = covering(kind, value, disabled_now)
            if enable:
                if not targets:
                    targets = [value]
                for target in targets:
                    tk = _key(kind, target)
                    add[:] = [x for x in add if _key(kind, x) != tk]
                    drop[:] = [x for x in drop if _key(kind, x) != tk]
                if covering(kind, value, disabled_now):
                    for target in covering(kind, value, disabled_now):
                        if target not in drop:
                            drop.append(target)
            else:
                tk = _key(kind, value)
                add[:] = [x for x in add if _key(kind, x) != tk]
                drop[:] = [x for x in drop if _key(kind, x) != tk]
                for target in targets:
                    gtk = _key(kind, target)
                    drop[:] = [x for x in drop if _key(kind, x) != gtk]
                if not targets:
                    add.append(value)
        if kind == "remove_content" and not enable:
            # Owner decision (brief 85, variant B): a disable outranks a
            # GENERATED mark. Staging a disable silently cancels the staged
            # mark of the same plugin, so the two never coexist in Pending.
            keys = {norm_key(v) for v in values}
            gen_add = self.edits["generated"]["add"]
            gen_add[:] = [x for x in gen_add if norm_key(x) not in keys]
        if persist:
            self.flush()

    def set_state(self, kind, value, enable, disabled_now):
        self.set_many(kind, [value], enable, disabled_now)

    def stage_generated(self, name, generated, persisted):
        """Stage a GENERATED membership toggle (brief 85): add = mark,
        drop = unmark. A toggle back to the persisted membership cancels the
        stage, so the net edit is what Apply persists. settings and the TOML
        stay untouched until then.
        """
        add, drop = self.edits["generated"]["add"], self.edits["generated"]["drop"]
        key = _key("generated", name)
        add[:] = [x for x in add if _key("generated", x) != key]
        drop[:] = [x for x in drop if _key("generated", x) != key]
        if generated != persisted:
            if generated and self._staged_disable(name):
                # A staged disable outranks the mark (variant B): refuse the
                # mark rather than let the two coexist. The UI blocks this
                # with a tooltip; this is the data-level safety net.
                self.flush()
                return
            (add if generated else drop).append(name)
        self.flush()

    def _staged_disable(self, name):
        """True when a remove_content disable is staged for this plugin."""
        nk = norm_key(name)
        return any(norm_key(v) == nk for v in self.edits["remove_content"]["add"])

    def drop_entries(self, items):
        """Forget specific staged edits. items: [(kind, action, value)].

        One disk write for the whole batch. Returns how many entries were removed.
        """
        removed = 0
        for kind, action, value in items:
            if kind not in KINDS or action not in ACTIONS:
                continue
            block = self.edits[kind][action]
            key = _key(kind, value)
            size = len(block)
            block[:] = [x for x in block if _key(kind, x) != key]
            removed += size - len(block)
        if removed:
            self.flush()
        return removed

    def effective(self, kind, disabled_now):
        drop = {_key(kind, x) for x in self.edits[kind]["drop"]}
        out = [x for x in disabled_now if _key(kind, x) not in drop]
        seen = {_key(kind, x) for x in out}
        for x in self.edits[kind]["add"]:
            if _key(kind, x) not in seen:
                out.append(x)
                seen.add(_key(kind, x))
        return out

    def entries(self):
        """(kind, action, value) for every staged edit, in display order."""
        out = []
        for kind in KINDS:
            for action in ACTIONS:
                for value in self.edits[kind][action]:
                    out.append((kind, action, value))
        return out

    def rows(self, categories=None, resolve=None):
        """(target, kind label, before, after, value, kind, action) per row."""
        out = []
        for kind, action, value in self.entries():
            label = "Path" if kind in PATH_KINDS else "Plugin"
            if kind == "generated":
                before, after = (
                    ("Active", "Generated") if action == "add"
                    else ("Generated", "Active")
                )
            else:
                before, after = (
                    ("Enabled", "Disabled") if action == "add"
                    else ("Disabled", "Enabled")
                )
            target = resolve(kind, value) if kind in PATH_KINDS and resolve else None
            if not target:
                if kind == "custom_paths":
                    target = short_custom(value)
                elif kind == "remove_data":
                    target = short_base(value, categories)
                else:
                    target = value
            out.append((target, label, before, after, value, kind, action))
        return out


def replace_paths(pack, pairs):
    """Staged edits follow a point replacement old->new (brief 68 addendum).

    remove_data and custom_paths values name data folders and ride the move;
    plugin kinds never name a folder. Returns the number of values rewritten.
    """
    from .text import remap_ref

    edits = PendingEdits(pack)
    if edits.is_empty():
        return 0
    changed = 0
    for kind in PATH_KINDS:
        for action in ACTIONS:
            values = edits.edits[kind][action]
            for i, v in enumerate(values):
                for old, new in pairs:
                    mapped = remap_ref(v, old, new)
                    if mapped is not None and mapped != v:
                        values[i] = mapped
                        changed += 1
                        break
    if changed:
        edits.flush()
    return changed
