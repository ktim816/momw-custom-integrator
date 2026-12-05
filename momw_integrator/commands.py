"""Pure command/path builders for terminal jobs. GTK-free; App keeps thin delegates."""

import os
import shlex
from pathlib import Path

from .tools import EXE_FLAGS


def tool_name(tools, key, fallback):
    path = tools.get(key)
    return os.path.basename(path) if path else fallback


def umo_command(tools, settings, action, pack="", mod=""):
    name = tool_name(tools, "umo", "umo")
    if action == "setup":
        return "./%s setup" % name
    if action == "remove":
        # Flags verbatim from `umo remove --help`: [--modlist <str>] {mod}.
        return "./%s remove --modlist %s %s" % (
            name, shlex.quote(pack), shlex.quote(mod)
        )
    parts = ["./%s" % name, "install"]
    if pack:
        flags = settings.umo_flags(pack)
        # The global site switch owns --beta; a stored per-pack value is ignored.
        # beta only applies to synced data, so sync is forced on with it.
        beta = bool(settings["use_beta_site"])
        flags["beta"] = beta
        if beta:
            flags["sync"] = True
        for flag, on in flags.items():
            if on:
                parts.append("--" + flag)
        for key, value in settings.umo_values(pack).items():
            value = value.strip()
            if value:
                parts += ["--" + key, shlex.quote(value)]
        parts.append(shlex.quote(pack))
    return " ".join(parts)


def configurator_command(tools, settings, mods_dir, pack, baseline_refresh=False):
    name = tool_name(tools, "configurator", "momw-configurator-linux-amd64")
    parts = ["./%s" % name, "config"]
    for key, flag in EXE_FLAGS.items():
        p = tools.get(key)
        if p:
            parts += [flag, shlex.quote(p)]
    if mods_dir:
        parts += ["--mod-basedir", shlex.quote(mods_dir)]
    if settings["openmw_cfg"]:
        parts += ["--openmw-cfg-out", shlex.quote(settings["openmw_cfg"])]
    if baseline_refresh:
        # Phase 1: the customization file is ignored entirely.
        parts.append("--no-customizations")
    elif settings["customizations"]:
        chosen = Path(os.path.expanduser(str(settings["customizations"])))
        auto = Path(cfg_file(settings)).parent / "momw-customizations.toml"
        # The configurator already auto-loads the OpenMW config dir's TOML; passing
        # the same file again applies every insert twice (duplicate content lines).
        if chosen.resolve() != auto.resolve():
            parts += [
                "--customization-files",
                shlex.quote(settings["customizations"]),
            ]
    # Each pass reads its own profile: the clean capture the Refresh set, the
    # reapply the stored list_flags. Extra arguments stay shared.
    profile = settings.refresh_flags(pack) if baseline_refresh else settings.flags(pack)
    parts += ["--" + f for f, on in profile.items() if on]
    if settings["use_beta_site"]:
        parts.append("--beta")
    extra = settings.extra(pack).strip()
    if extra:
        parts += shlex.split(extra)
    parts.append(shlex.quote(pack))
    return " ".join(parts)


def cfg_file(settings):
    """Path of the generated openmw.cfg, the real artifact of a configure job."""
    for key in ("openmw_cfg", "cfg_path", "cfg"):
        value = settings.data.get(key)
        if value:
            return os.path.expanduser(str(value))
    return os.path.expanduser("~/.config/openmw/openmw.cfg")


def artifact_stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def pack_root(packs, mods_dir, pack):
    """Folder of a pack, for fingerprinting; falls back to the mods layout."""
    for ml in packs or []:
        if ml.name == pack:
            return ml.root
    return os.path.join(mods_dir or "", pack)


def has_tool(tools, key):
    return bool(tools.get(key))


def remove_command(root, pack, mode):
    if mode == "trash":
        return "gio trash %s" % shlex.quote(root), "Trash " + pack
    return "rm -rf -- %s" % shlex.quote(root), "Delete " + pack


def _delete_guard(path, root, mods_dir, home):
    """One path against one named root; empty string means approved."""
    if root is None:
        return "the root folder is not set"
    raw = str(path)
    if ".." in Path(raw).parts or any(c in raw for c in "*?[]"):
        return "traversal or glob characters are refused"
    p = Path(raw)
    try:
        if p.is_symlink():
            return "symlinked folders are refused"
        rp = p.resolve()
        r = Path(root).resolve()
    except (OSError, RuntimeError) as exc:
        return "cannot resolve the path (%s)" % exc
    if rp == r or rp == home or (mods_dir and rp == Path(mods_dir).resolve()):
        return "refusing to delete the root itself"
    try:
        rel = rp.relative_to(r)
    except ValueError:
        return "resolves outside the named root"
    if len(rel.parts) != 1:
        return "not exactly one component under the root"
    return ""


def deletion_plan(targets, mods_dir, cache_dir):
    """Guarded permanent-deletion plan for whole custom mods (brief 25).

    Only two named roots are deletable: <mods_dir>/custom/umo and
    <cache_dir>/archive-cache, exactly one component under each. Any
    failed guard cancels the WHOLE target - never a partial deletion.
    Returns (approved, refused): approved [(name, [paths])], refused
    [(name, reason)]. An absent cache entry stays in the plan and is
    reported "not found" at execution, never silently skipped.
    """
    home = Path.home().resolve()
    umo_root = os.path.join(mods_dir, "custom", "umo") if mods_dir else None
    cache_root = os.path.join(cache_dir, "archive-cache") if cache_dir else None
    approved, refused = [], []
    for name, mod_path in targets:
        entries = [(mod_path, umo_root)]
        if cache_root is not None:
            entries.append((os.path.join(cache_root, name), cache_root))
        reason = ""
        paths = []
        for path, root in entries:
            why = _delete_guard(path, root, mods_dir, home)
            if why:
                reason = "%s: %s" % (path, why)
                break
            paths.append(str(path))
        if reason:
            refused.append((name, reason))
        else:
            approved.append((name, paths))
    return approved, refused
