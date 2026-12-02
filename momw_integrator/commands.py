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
        for flag, on in settings.umo_flags(pack).items():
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
    # One flag set for both passes, taken from the same modal: switches and
    # extra arguments alike. The only intended difference between the clean
    # capture and the reapply is --no-customizations above.
    parts += ["--" + f for f, on in settings.flags(pack).items() if on]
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
