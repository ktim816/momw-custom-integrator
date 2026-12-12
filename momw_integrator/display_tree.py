"""Display tree for data paths.

The category level (Animation, Architecture, Audio, ...) is never shown. The
root node is the mod folder. The tail is collapsed unless it carries meaning:

  * Data Files / Data files / main / vfs are transparent, but ONLY when they are
    the single child of their parent among the known data paths. If a folder
    holds 'Data Files' next to '00 Core', both are real options and both stay;
  * a component repeating the name of its parent is dropped;
  * a non-numbered wrapper shared by EVERY path of the mod is dropped, but only
    when removing it leaves each tail empty or starting with a numbered folder;
  * a single remaining non-numbered component is a wrapper -> dropped;
  * anything else becomes nested child nodes.

Paths outside the pack root (the vanilla Morrowind data dir) become a locked
standalone root labelled by the game folder, without the transparent leaf.

Ordering follows the input list, which is openmw.cfg order. Collapsing is purely
visual: every node keeps the REAL relative prefix, so a removeData rule written
on a collapsed root still cascades to every path below it.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .text import normalize_path_part

TRANSPARENT = {"datafiles", "main", "vfs"}


def is_numbered(name):
    return bool(re.match(r"^\d", name))


def norm_key(raw):
    parts = [normalize_path_part(p) for p in str(raw).split(os.sep)]
    return "/".join(p for p in parts if p)


def split_base(path, root_dir):
    rel = os.path.relpath(path, root_dir)
    if rel.startswith(".."):
        # Outside the pack: vanilla game data. Absolute prefix marks it locked.
        p = Path(path)
        if normalize_path_part(p.name) in TRANSPARENT and p.parent.name:
            label = p.parent.name
        else:
            label = (p.parent.name + " / " + p.name) if p.parent.name else p.name
        return label, path, []
    parts = [p for p in rel.split(os.sep) if p not in (".", "")]
    if not parts:
        return os.path.basename(path), path, []
    if len(parts) == 1:
        return parts[0], parts[0], []
    return parts[1], os.path.join(parts[0], parts[1]), parts[2:]


def split_custom(path):
    parts = Path(path).parts
    for marker in ("umo", "custom"):
        if marker in parts:
            i = parts.index(marker)
            if i + 1 < len(parts):
                prefix = os.path.join(*parts[: i + 2])
                return parts[i + 1], prefix, list(parts[i + 2 :])
    return Path(path).name, path, []


def _cleaned_tail(tail, root_label, keep=()):
    """(orig_index, part) pairs left after transparency + repeat removal.

    Data Files / Data files / main / vfs are packaging conventions and drop out
    when they are the single data option under their parent. A transparent folder
    that sits BESIDE other data options is itself a real option and stays (its
    index lands in ``keep``); a folder holding 'Data Files' beside 'Changelogs'
    and 'Readme' still has exactly one data root, because only data paths are
    listed, so the transparent leaf collapses there.
    """
    prev = normalize_path_part(root_label)
    out = []
    for i, part in enumerate(tail):
        norm = normalize_path_part(part)
        if norm in TRANSPARENT and i not in keep:
            continue
        if norm == prev:
            continue
        out.append((i, part))
        prev = norm
    return out


def _resource_option_indices(tails):
    """Transparent components that are real data options beside siblings.

    Every listed path is a data root (it carries RESOURCE_DIRS or plugins), so a
    transparent LEAF is a selectable option whenever another data option shares
    its parent. A transparent component that is not itself a data root - a
    resource-less pass-through wrapper - is never kept. Returns one set of
    component indices to keep per tail (brief 57).
    """

    def key(comps):
        return "/".join(normalize_path_part(c) for c in comps)

    data_roots = {key(t) for t in tails}
    siblings = {}
    for t in tails:
        for i in range(len(t)):
            siblings.setdefault(key(t[:i]), set()).add(normalize_path_part(t[i]))
    out = []
    for t in tails:
        keep = set()
        for i, part in enumerate(t):
            if normalize_path_part(part) not in TRANSPARENT:
                continue
            is_root = i == len(t) - 1 or key(t[: i + 1]) in data_roots
            if is_root and len(siblings[key(t[:i])]) > 1:
                keep.add(i)
        out.append(keep)
    return out


def _shared_wrapper_indices(cleaned_tails):
    """Indices of a shared archive wrapper that may be hidden.

    A wrapper is hidden only when EVERY known path of the mod runs through it.
    If the mod folder is itself a data root (some cleaned tail is empty), a lone
    child component is a real overlay option: 'AlmalexiaRedone' plus
    'AlmalexiaRedone/HD' must stay two selectable rows, because HD/textures is
    layered on top of the mod's own textures.
    """
    if any(not c for c in cleaned_tails):
        return set()
    nonempty = [c for c in cleaned_tails if c]
    if not nonempty:
        return set()
    firsts = {normalize_path_part(c[0][1]) for c in nonempty}
    if len(firsts) != 1:
        return set()
    if is_numbered(nonempty[0][0][1]):
        return set()
    for c in nonempty:
        rest = c[1:]
        if rest and not is_numbered(rest[0][1]):
            return set()
    return {c[0][0] for c in nonempty}


@dataclass
class DisplayNode:
    label: str
    key: str
    raw: str
    real: str = ""
    full: str = ""
    is_root: bool = False
    synthetic: bool = False
    locked: bool = False
    order: int = 0
    paths: list = field(default_factory=list)
    children: dict = field(default_factory=dict)
    stale: bool = field(default=False, repr=False, compare=False)
    pairs: list = field(default_factory=list, repr=False, compare=False)
    replaced: bool = field(default=False, repr=False, compare=False)
    parent: "DisplayNode | None" = field(default=None, repr=False, compare=False)

    def child(
        self,
        label,
        key,
        raw,
        is_root=False,
        order=0,
        synthetic=False,
        locked=False,
        real="",
    ):
        node = self.children.get(key)
        if node is None:
            node = DisplayNode(
                label,
                key,
                raw,
                real=real or raw,
                is_root=is_root,
                synthetic=synthetic,
                locked=locked,
                order=order,
            )
            node.parent = self
            self.children[key] = node
        return node

    def walk(self):
        yield self
        for node in self.children.values():
            yield from node.walk()


def build_display_tree(paths, root_dir, custom=False, extra_rules=()):
    groups = {}
    for seq, p in enumerate(paths):
        label, prefix, tail = split_custom(p) if custom else split_base(p, root_dir)
        group = groups.get(prefix)
        if group is None:
            group = {"label": label, "order": seq, "items": []}
            groups[prefix] = group
        group["items"].append((p, tail, seq))

    root = DisplayNode("", "", "")
    for prefix, group in groups.items():
        label = group["label"]
        locked = (not custom) and os.path.isabs(prefix)
        keep_sets = _resource_option_indices([tail for _p, tail, _s in group["items"]])
        cleaned = [
            _cleaned_tail(tail, label, keep)
            for (_p, tail, _s), keep in zip(group["items"], keep_sets)
        ]
        wrapper = _shared_wrapper_indices(cleaned)
        # Count options after cleanup: a name-repeating wrapper must not mask them.
        child_count = len({c[0][1] for c in cleaned if c})
        # A mod with a single data root has no options to choose between.
        single_root = len(group["items"]) == 1
        # The mod folder is itself a data root when some path ends right at it.
        # A lone child is then an overlay layered on top, not archive packaging.
        root_is_data = any(not c for c in cleaned)

        node = root.child(
            label,
            norm_key(prefix),
            prefix,
            is_root=True,
            order=group["order"],
            locked=locked,
            real=prefix,
        )
        for (p, tail, seq), clean in zip(group["items"], cleaned):
            node.paths.append(p)
            remaining = [(i, part) for i, part in clean if i not in wrapper]
            if remaining and single_root and not is_numbered(remaining[-1][1]):
                # One data root with a non-numbered leaf: the whole chain is
                # archive packaging, so it collapses into the mod row.
                remaining = []
            if len(remaining) == 1:
                part = remaining[0][1]
                # With several direct options, or with the mod folder itself being
                # a data root, a lone non-numbered child must stay visible.
                if not is_numbered(part) and child_count <= 1 and not root_is_data:
                    remaining = []
            if not remaining:
                node.full = p
                continue
            visible_idx = {i for i, _part in remaining}
            acc = prefix
            branch = node
            for i, part in enumerate(tail):
                acc = os.path.join(acc, part)
                if i not in visible_idx:
                    continue
                # The folder this row really points at: keep walking through any
                # transparent leaf that immediately follows the visible part.
                real = acc
                for follow in tail[i + 1 :]:
                    if normalize_path_part(follow) not in TRANSPARENT:
                        break
                    real = os.path.join(real, follow)
                branch = branch.child(part, norm_key(acc), acc, order=seq, real=real)
                branch.paths.append(p)
            branch.full = p

    # Stale removeData rules are mod-relative and carry no category. Split them
    # and attach under the matching mod root instead of listing them flat.
    tail_order = len(paths)
    existing = sorted(
        [n for n in root.children.values() if n.is_root], key=lambda n: n.order
    )
    for i, rule in enumerate(extra_rules):
        raw = str(rule).strip().strip("/")
        parts = [p for p in raw.split(os.sep) if p]
        if not parts:
            continue
        head, rest = parts[0], parts[1:]
        head_key = normalize_path_part(head)
        target = None
        for node in existing:
            if normalize_path_part(node.label) == head_key:
                target = node
                break
        if target is None:
            target = root.child(
                head,
                head_key,
                head,
                is_root=True,
                order=tail_order + i,
                synthetic=True,
                real=head,
            )
            existing.append(target)
        acc = target.raw
        branch = target
        for part in rest:
            acc = os.path.join(acc, part)
            branch = branch.child(
                part, norm_key(acc), acc, order=tail_order + i, synthetic=True, real=acc
            )
        branch.synthetic = True
    return root


def flatten(root):
    return [node for node in root.walk() if node.label]


def label_chain(node):
    labels = []
    while node is not None and node.label:
        labels.append(node.label)
        node = node.parent
    return "/".join(reversed(labels))
