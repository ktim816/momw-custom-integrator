"""Build the temporary mlox working directory for a Sort run (brief 01).

mlox reads a ``./mlox`` repository relative to its cwd and a ``-f`` input
list. The real rule files are never modified: the repository is built from
COPIES. Shared base/user are copied as-is; the pack's individual rule files
are concatenated into mlox_my_rules.txt in REVERSE dialog order, because mlox
keeps the FIRST matching rule (my_rules > user > base) while the dialog's
model is "later files override earlier". A lowest-priority [Order] block
encoding the seed order is appended to the base copy so mlox preserves the
plugin-order.yml positions wherever the real rules are silent.

mlox only understands .esp/.esm. Every other extension (.omwaddon,
.omwscripts -> .esp; .omwgame -> .esm) is mapped in the input list AND the
rule copies, then mapped back on output. A name collision is an explicit
error, never a silent drop.
"""

import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import rule_paths

# Extensions mlox understands stay untouched; .omwgame is a master, every
# other unknown extension is treated as a plugin.
_MASTER_EXT = ".omwgame"


def map_plugin_name(name):
    """Map one plugin name to an extension mlox understands."""
    stem, ext = os.path.splitext(name)
    ext_l = ext.lower()
    if ext_l in (".esp", ".esm"):
        return name
    return stem + (".esm" if ext_l == _MASTER_EXT else ".esp")


def build_name_map(plugins):
    """Return (forward, reverse) name maps; raise on a collision.

    forward: original -> mapped. reverse: lowered mapped -> original. Two
    distinct originals mapping to one mlox name (case-insensitive) would lose
    a plugin silently, so that is a hard error.
    """
    forward = {}
    reverse = {}
    for p in plugins:
        m = map_plugin_name(p)
        key = m.lower()
        if key in reverse and reverse[key] != p:
            raise ValueError(
                "mlox name collision: %r and %r both map to %r"
                % (reverse[key], p, m)
            )
        forward[p] = m
        reverse[key] = p
    return forward, reverse


def ext_substitutions(forward):
    """The source->target extension pairs actually used by the input names."""
    subs = {}
    for orig, mapped in forward.items():
        oe = os.path.splitext(orig)[1].lower()
        me = os.path.splitext(mapped)[1].lower()
        if oe != me:
            subs[oe] = me
    return subs


def map_rule_text(text, subs):
    """Rewrite extension suffixes in a rule copy (exact names and wildcards).

    ``Foo.omwaddon`` and ``*.omwaddon`` both become ``.esp``; a wildcard may
    then also match real .esp names (accepted brief 01 risk).
    """
    for src, dst in subs.items():
        text = re.sub(re.escape(src) + r"\b", dst, text, flags=re.IGNORECASE)
    return text


def slot_for(base_yml, y):
    """The skeleton slot a custom with yml index y inserts after.

    Counts base entries whose yml index is strictly below y; a custom sharing
    a base entry's index therefore lands BEFORE that base entry. Shared with
    the legacy sort_plugins until that engine is removed (brief 01).
    """
    slot = 0
    for pos, by in enumerate(base_yml):
        if by is not None and by < y:
            slot = pos + 1
    return slot


def build_seed_input(base_plugins, custom_plugins, yml_index):
    """Base skeleton with custom plugins placed at their plugin-order.yml slots.

    This is the seed-position logic moved out of sort_plugins: mlox applies the
    real rules on top, so no [Order]/[NearEnd] handling happens here. Customs
    without a yml index go to the end in name order.
    """
    base_set = {b.lower() for b in base_plugins}
    skeleton = list(base_plugins)
    customs = [p for p in custom_plugins if p.lower() not in base_set]
    base_yml = [yml_index.get(b.lower()) for b in skeleton]

    after_slots = defaultdict(list)
    end_queue = []
    for p in sorted(customs, key=lambda p: (yml_index.get(p.lower(), 10**9), p)):
        y = yml_index.get(p.lower())
        if y is not None:
            after_slots[slot_for(base_yml, y)].append(p)
        else:
            end_queue.append(p)

    result = list(after_slots.get(0, []))
    for i, b in enumerate(skeleton):
        result.append(b)
        result.extend(after_slots.get(i + 1, []))
    result.extend(end_queue)
    return result


@dataclass
class MloxRepo:
    tmp: str
    input_path: str
    repo_dir: str
    seed: list = field(default_factory=list)
    forward: dict = field(default_factory=dict)
    reverse: dict = field(default_factory=dict)

    def cleanup(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)


def build_repository(rule_pack, base_plugins, custom_plugins, yml_index,
                     mlox=None):
    """Create the temp cwd with the input list and the copied mlox repository.

    Returns an MloxRepo; the caller owns cleanup(). Reads create nothing in the
    user's rule directories.
    """
    directory = Path(mlox) if mlox else rule_paths.mlox_dir()
    all_plugins = list(base_plugins) + [
        p for p in custom_plugins if p.lower() not in {b.lower() for b in base_plugins}
    ]
    forward, reverse = build_name_map(all_plugins)
    subs = ext_substitutions(forward)
    seed = build_seed_input(base_plugins, custom_plugins, yml_index)
    mapped_seed = [forward[p] for p in seed]

    tmp = tempfile.mkdtemp(prefix="momw-mlox-")
    repo = Path(tmp) / "mlox"
    repo.mkdir()

    def read_src(path):
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    # Shared base/user copies. mlox always reads user before base, so their
    # dialog order has no effect here; the seed-order pseudo-rules ride in the
    # base copy (read last = lowest priority).
    base_text = map_rule_text(read_src(directory / "mlox_base.txt"), subs)
    pseudo = "[Order]\n" + "\n".join(mapped_seed) + "\n"
    (repo / "mlox_base.txt").write_text(base_text + "\n" + pseudo, encoding="utf-8")
    (repo / "mlox_user.txt").write_text(
        map_rule_text(read_src(directory / "mlox_user.txt"), subs), encoding="utf-8"
    )

    # Individual pack files, reversed dialog order -> mlox first-wins preserves
    # the dialog's "later overrides".
    individual = [
        n for n in rule_paths.ordered_names(directory, rule_pack)
        if n not in rule_paths.SHARED_RULE_NAMES
    ]
    chunks = [
        map_rule_text(read_src(directory / rule_pack / n), subs)
        for n in reversed(individual)
    ]
    (repo / rule_paths.MY_RULES_NAME).write_text("\n".join(chunks), encoding="utf-8")

    input_path = Path(tmp) / "list.txt"
    input_path.write_text("\n".join(mapped_seed) + "\n", encoding="utf-8")
    return MloxRepo(tmp, str(input_path), str(repo), seed, forward, reverse)