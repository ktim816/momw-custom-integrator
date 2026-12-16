"""Pending-edit rule arithmetic: relative keys, ancestor coverage, expand/collapse.

GTK-free; the GUI keeps thin delegates that own the model/pending guards.
"""

import os


def rel_key(path, root):
    """Normalized removeData form: relative to root, whatever came in.

    Values arrive both ways - absolute from node.paths, relative from node.raw
    and from rules already on disk. Calling relpath on a relative value would
    resolve it against the working directory and produce a nonsense key.
    """
    from .pending import norm_key

    if not os.path.isabs(path):
        return norm_key(path)
    try:
        return norm_key(os.path.relpath(path, root))
    except ValueError:
        return norm_key(path)


def rule_ancestors(path, disk, root):
    """removeData rules that disable this path, including ancestor rules.

    covering() matches equality, a trailing fragment, or a descendant rule, but
    not the ancestor case - which is exactly how state_pre reports a child as
    disabled. Finding the responsible rule the same way makes the toggle work.
    """
    from .pending import norm_key

    rel = rel_key(path, root)
    out = []
    for rule in disk:
        r = norm_key(rule)
        if not r:
            continue
        if rel == r or rel.startswith(r + "/") or rel.endswith("/" + r):
            out.append(rule)
    return out


def expand_for_enable(values, disk, base_paths, root):
    """(ancestor rules to lift, sibling paths to block explicitly).

    removeData is prefix-based, so "parent off, one child on" cannot be a single
    rule. Lifting the ancestor and naming the remaining children gives every
    checkbox its own entry, which is how the custom tables already behave.
    """
    from .pending import norm_key

    rules = []
    for value in values:
        for rule in rule_ancestors(value, disk, root):
            if rule not in rules:
                rules.append(rule)
    if not rules:
        return [], []
    keys = {norm_key(r) for r in rules}
    keep = {rel_key(v, root) for v in values}
    siblings = []
    for path in base_paths:
        rel = rel_key(path, root)
        if not any(rel == k or rel.startswith(k + "/") for k in keys):
            continue
        if any(rel == k or rel.startswith(k + "/") for k in keep):
            continue
        siblings.append(rel_key(path, root))
    return rules, siblings


def collapse_for_disable(values, pending, base_paths, root):
    """Cancel a staged lift when the whole rule ends up blocked again.

    Coverage is judged over this click plus everything already staged as a
    block: disabling children one at a time reaches the original state only on
    the last click, and looking at that click alone would never see the rule
    fully covered - leaving drop plus N adds pending while the effective order
    is already back to what the ancestor rule said.
    """
    from .pending import norm_key

    drop = pending.edits["remove_data"]["drop"]
    if not drop:
        return [], []
    add = pending.edits["remove_data"]["add"]
    keys = {rel_key(v, root) for v in values}
    keys.update(rel_key(x, root) for x in add)
    base_keys = [rel_key(p, root) for p in base_paths]
    cancelled, covered = [], set()
    for rule in list(drop):
        r = norm_key(rule)
        if not r:
            continue
        under = [k for k in base_keys if k == r or k.startswith(r + "/")]
        if not under:
            continue
        if all(any(k == v or k.startswith(v + "/") for v in keys) for k in under):
            cancelled.append(rule)
            covered.update(under)
    if cancelled:
        drop[:] = [x for x in drop if x not in cancelled]
        add[:] = [x for x in add if rel_key(x, root) not in covered]
        pending.flush()
    return cancelled, sorted(covered)


def pack_fingerprint(model, root):
    """Identity of the loaded pack: exact path and plugin sets, order-free.

    The clean content snapshot rides along: a Refresh Baseline changes the
    duplicate-insert verdicts without touching the plugin sets (owner 12-16).
    """
    from . import baseline

    m = model
    if not m:
        return None
    base = tuple(sorted(m.get("base_paths") or []))
    plugins = tuple(sorted(m.get("base_plugins") or []))
    snap = baseline.load(m.get("name"))
    content = tuple(sorted(snap.get("content") or [])) if snap else ()
    return (root, hash(base), hash(plugins), hash(content))


def refresh_effective(model, pending):
    """Recompute the effective blacklists from disk state plus staged edits."""
    m = model
    m["remove_data"] = pending.effective("remove_data", m["disk_remove_data"])
    m["remove_content"] = pending.effective(
        "remove_content", m["disk_remove_content"]
    )
    m["custom_off_paths"] = set(
        pending.effective("custom_paths", m["disk_off_paths"])
    )
    m["custom_off_plugins"] = set(
        pending.effective("custom_plugins", m["disk_off_plugins"])
    )


def custom_enabled(model, custom_lists, is_path, value):
    """Enable state including staged edits."""
    m = model or {}
    off = m.get("custom_off_paths" if is_path else "custom_off_plugins")
    if off is None:
        return custom_lists.enabled(is_path, value)
    return value not in off
