"""Block the plugins that live inside blocked data paths.

A plugin file sits in one folder but is loaded through a data path. Blocking a
folder must therefore only drop the plugin when no remaining active path still
reaches it - otherwise a mod shipping the same file through a second option would
silently lose its content.

plugin_homes in the model already carries the link, so nothing is rescanned here.
Auto-staged names are remembered on disk: lifting a path block must release only
the plugins this mechanism blocked, never ones the user staged by hand.
"""

import json
from pathlib import Path

from .pending import norm_key


# Tags are "kind:plugin" with no list name, so a refusal recorded in one pack
# would silence the same plugin in every other pack. The active list scopes the
# storage instead of the tag, which keeps every existing call site working.
_ACTIVE = None


def set_active_list(name):
    """Select the pack whose auto/optout registries are read and written."""
    global _ACTIVE
    _ACTIVE = name or None


def _scoped(legacy_name):
    from . import config

    base = Path(config.STATE_FILE).parent
    if not _ACTIVE:
        return base / legacy_name
    folder = base / legacy_name[:-5]
    folder.mkdir(parents=True, exist_ok=True)
    return folder / ("%s.json" % _ACTIVE)


def _registry_file():

    return _scoped("auto-off-plugins.json")


def load_auto():
    try:
        raw = json.loads(_registry_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def save_auto(names):
    path = _registry_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(names), indent=2), encoding="utf-8")
    except OSError:
        pass


def _under(home, rule):
    """True when home is the blocked path itself or sits beneath it.

    Deliberately one-directional, unlike pending.covering: a blocked child must
    not mark its parent as blocked. The suffix case covers rules stored as a
    relative fragment.
    """
    h, r = norm_key(home), norm_key(rule)
    if not r:
        return False
    return h == r or h.startswith(r + "/") or h.endswith("/" + r)


def reachable(home, active_paths):
    h = norm_key(home)
    for path in active_paths:
        a = norm_key(path)
        if a and (h == a or h.startswith(a + "/")):
            return True
    return False


def _prefixes(key):
    """Component-aligned ancestors, including the key itself."""
    parts = key.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _slices(key):
    """Every contiguous component run: ancestors, trailing fragments, children.

    removeData rules are stored as relative fragments such as
    "Groundcover/LushSynthesis", so a path must match not only its absolute
    ancestors but also any trailing run and any run the rule is a parent of.
    Enumerating the runs once per path replaces a scan over every rule.
    """
    parts = key.split("/")
    n = len(parts)
    out = set()
    for start in range(n):
        for end in range(start + 1, n + 1):
            out.add("/".join(parts[start:end]))
    out.discard("")
    return out


def split_plugins(all_paths, disabled_paths, homes):
    """(cut_off, reachable_again) as lower-case plugin keys.

    Membership tests against prebuilt sets, so the cost is paths x depth rather
    than paths x rules. A plugin is cut off only when none of its homes has an
    active ancestor, which keeps files reachable through a second option alive.
    """
    blocked = {norm_key(r) for r in disabled_paths if r}
    blocked.discard("")
    active = set()
    for path in all_paths:
        key = norm_key(path)
        if not key:
            continue
        if _slices(key) & blocked:
            continue
        active.add(key)

    cut, back = [], []
    for low, places in homes.items():
        alive = False
        for home in places:
            key = norm_key(home)
            if key and any(a in active for a in _prefixes(key)):
                alive = True
                break
        (back if alive else cut).append(low)
    return cut, back


def _optout_file():

    return _scoped("plugin-follow-optout.json")


def load_optout():
    try:
        raw = json.loads(_optout_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def save_optout(tags):
    path = _optout_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(tags), indent=2), encoding="utf-8")
    except OSError:
        pass


def plugins_under(homes, paths):
    """Lower-name keys of plugins with at least one home under any of paths.

    Used to clear opt-outs: touching a folder re-opens the question for the
    plugins inside it, while unrelated refusals stay in force.
    """
    keys = {norm_key(p) for p in paths if p}
    keys.discard("")
    out = set()
    for low, places in homes.items():
        for home in places:
            key = norm_key(home)
            if key and (_slices(key) & keys):
                out.add(low)
                break
    return out


def refuse_follow(values, kind=None):
    """Record that the user rejected the automatic block for these plugins."""
    auto = load_auto()
    auto = {x if ":" in x else "custom_plugins:" + x for x in auto}
    optout = load_optout()
    kinds = (kind,) if kind else ("remove_content", "custom_plugins")
    changed = False
    for value in values:
        low = str(value).lower()
        for pk in kinds:
            tag = pk + ":" + low
            if tag in auto:
                auto.discard(tag)
                changed = True
            optout.add(tag)
    save_auto(auto)
    save_optout(optout)
    return changed


def follow_path_blocks(m, pending, enable, paths_changed=None):
    """Block the plugins whose every home sits under a blocked data path.

    Both directions are scoped to the folder being toggled. Releasing does not
    require an auto tag: a plugin already blocked on disk belongs to its folder
    just the same, and leaving it behind would break the symmetry the toggle
    promises. The scope is what keeps this safe - without it every reachable
    plugin in the pack would be switched back on.

    An explicit refusal still wins, until the folder itself is touched again.
    Returns (count, touched); the caller refreshes the model and patches the GUI.
    """
    homes = m.get("plugin_homes") or {}
    blocked = set(m["custom_off_paths"]) | set(m["remove_data"])
    all_paths = list(m["custom_paths"]) + list(m["base_paths"])
    cut, back = split_plugins(all_paths, blocked, homes)

    auto = load_auto()
    auto = {x if ":" in x else "custom_plugins:" + x for x in auto}
    optout = load_optout()
    scope = set()
    if paths_changed:
        scope = plugins_under(homes, paths_changed)
        for low in scope:
            optout.discard("remove_content:" + low)
            optout.discard("custom_plugins:" + low)

    base_exact = {n.lower(): n for n in m["base_plugins"]}
    custom_exact = {n.lower(): n for n in m["custom_plugins"]}
    tables = (
        (
            "remove_content",
            base_exact,
            set(m["remove_content"]),
            m["disk_remove_content"],
        ),
        (
            "custom_plugins",
            custom_exact,
            set(m["custom_off_plugins"]),
            m["disk_off_plugins"],
        ),
    )
    block, release = {}, {}

    for low in cut:
        # Blocking is scoped to the toggled folder too: a plugin whose homes
        # never sat under any active path was unreachable before this click
        # and is none of its business.
        if paths_changed and low not in scope:
            continue
        for pk, exact_map, off, _disk in tables:
            if low not in exact_map:
                continue
            exact = exact_map[low]
            if exact in off or (pk + ":" + low) in optout:
                break
            block.setdefault(pk, []).append(exact)
            auto.add(pk + ":" + low)
            break

    if enable and scope:
        for low in back:
            if low not in scope:
                continue
            for pk, exact_map, off, _disk in tables:
                if low not in exact_map:
                    continue
                exact = exact_map[low]
                tag = pk + ":" + low
                if exact in off and tag not in optout:
                    release.setdefault(pk, []).append(exact)
                    auto.discard(tag)
                break

    # Diff the staged set, not its size: returning to the original state cancels
    # an edit rather than adding one, so a net count of zero hid real changes and
    # left rows painted as Pending with nothing behind them.
    before = set(pending.entries())
    for pk, names in block.items():
        disk = next(t[3] for t in tables if t[0] == pk)
        pending.set_many(pk, names, False, disk)
    for pk, names in release.items():
        disk = next(t[3] for t in tables if t[0] == pk)
        pending.set_many(pk, names, True, disk)
    delta = before ^ set(pending.entries())
    touched = {}
    for pk, _action, value in delta:
        touched.setdefault(pk, []).append(value)
    count = len(delta)
    save_auto(auto)
    save_optout(optout)
    return count, touched
