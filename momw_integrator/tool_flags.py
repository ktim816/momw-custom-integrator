"""Current CLI flags of momw-configurator and umo, read from their local --help.

Brief 61 (owner rework 12-13): the tools' own OFFLINE help is the only source —
configurator `<bin> config --help`, umo `<bin> install --help`. The help runs
ONCE per process (the first dialog open) and is then session-cached until
restart; there is NO refresh button. The owner accepts that a Tools Pack update
is not picked up inside a running session. Owner 12-14: a successful read also
persists against the binary's identity (path + mtime_ns + size, the OpenMW
probe's key), so a warm app start answers from disk without launching the tool.
The binary is resolved dynamically inside the selected Tools Pack
(tools.ToolSet), never hardcoded; a missing/unreadable binary is an explicit
error naming the path (Retry is offered only for that case).

Both help layouts share one grammar once box-drawing is stripped: an option line
is `--long[, -s] [METAVAR] [prose]`, and the prose may continue on the following
indented lines (the configurator puts the whole description there). parse_help
joins those continuations into the FULL help. A metavar (configurator: an
UPPERCASE token, possibly hyphenated; umo: a <str>/<int> placeholder) marks a
value option; its absence marks a switch. Short flags are stripped from the
prose but NEVER exposed: the dialogs and the command builders use long options
only (upstream short flags collide: umo -s = sync/skip-momw, -P =
no-presynced/enable-postprocessing).

The dialog shows the app's usage whitelist (settings owns the constants): the
configurator user switches (DEFAULT_FLAGS) and the umo switches/values
(UMO_DEFAULT_FLAGS / UMO_DEFAULT_VALUES). A shown flag whose joined help is empty
is DISABLED with a "no upstream help" tooltip, never hidden (owner rework 12-13:
disable the description-less, do not cut flags). Tool-path injectors and internal
outputs are not user switches and never enter the grid. Mutually exclusive pairs
are enforced in the UI.

A failed run or a usage flag absent from the help is an explicit error, never a
silent stale. The flag request budget is 0 (no network).
"""

import json
import os
import re
import subprocess

from . import sandbox
from . import umo_mods
from .atomic import atomic_write_text
from .config import TOOLS_FLAGS_FILE
from .settings import DEFAULT_FLAGS, UMO_DEFAULT_FLAGS, UMO_DEFAULT_VALUES

# The subcommand whose flags the app reads for each tool.
_HELP_COMMAND = {"configurator": "config", "umo": "install"}

# Mutually exclusive pairs enforced in the UI (turning one on turns the other off).
CONFIGURATOR_EXCLUSIVE = (("enlightened-flames", "skip-enlightened-flames"),)

# Once-per-process help cache (owner rework 12-13): keyed by tool, filled on the
# first successful read, never refreshed inside the session.
_SESSION = {}

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_BOX = re.compile(r"[╭╮╰╯─│┃┌┐└┘├┤┬┴┼━┏┓┗┛┣┫┳┻╋]")
_LONG = re.compile(r"^(--[\w-]+)(.*)$")
# A metavar is a leading run of UPPERCASE tokens (PATH, MOMW URL,
# CUSTOMIZATION-FILES) or a <placeholder>, anchored at the head of the option
# line so an uppercase word inside the prose is never mistaken for one.
_METAVAR_HEAD = re.compile(r"^(<[^>]+>|[A-Z][A-Z0-9_-]+(?:\s+[A-Z][A-Z0-9_-]+)*)")
_SHORT = re.compile(r"(?:,\s*|\s)(-[a-zA-Z0-9])(?=\s|$|,)")
_HEADERS = {"options", "options:", "arguments", "arguments:", "commands",
            "commands:"}


class BinaryError(RuntimeError):
    """The tool binary is missing/unreadable; the dialog offers Retry for this."""


def _clean(line):
    return _BOX.sub(" ", _ANSI.sub("", line)).strip()


def _is_prose(text):
    """True when the text carries a lowercase word, i.e. real description prose
    rather than a bare metavar/usage fragment like `PATH, -O PATH`."""
    return bool(re.search(r"[a-z]{2}", text or ""))


def _is_header(line):
    low = line.lower()
    return low in _HEADERS or low.startswith("usage:")


def parse_help(text):
    """{flag: {help, switch}} from one --help document, both layouts.

    Continuation lines (indented prose under an option) are joined into the
    option's full help. `help` is "" when the option carries no description
    prose (a bare metavar/usage fragment). Short flags are stripped from the
    prose but never returned: the app uses long options only.
    """
    out = {}
    current = None
    for raw in (text or "").splitlines():
        line = _clean(raw)
        if not line:
            current = None
            continue
        if line.startswith("--"):
            m = _LONG.match(line)
            if not m:
                current = None
                continue
            long, rest = m.group(1)[2:], m.group(2)
            sh = _SHORT.search(rest)
            work = rest.replace(sh.group(1), " ", 1) if sh else rest
            work = work.lstrip(" ,")
            # A metavar sits at the HEAD of the option line (PATH, MOMW URL,
            # CUSTOMIZATION-FILES, <str>): a leading run of UPPERCASE tokens or
            # a <placeholder>. Prose starts with a lowercase/mixed-case word, so
            # an uppercase word INSIDE the description (e.g. "MOMW Post
            # Processing Pack") must not turn a switch into a value option.
            mv = _METAVAR_HEAD.match(work)
            if mv:
                tail = work[mv.end():].strip(" ,")
                switch = False
            else:
                tail = work.strip(" ,")
                switch = True
            out[long] = {
                "help": tail if _is_prose(tail) else "",
                "switch": switch,
            }
            current = long
        elif current is not None and not _is_header(line):
            if _is_prose(line):
                out[current]["help"] = (out[current]["help"] + " " + line).strip()
        else:
            current = None
    out.pop("help", None)
    return out


def _help_argv(tool, binary):
    command = _HELP_COMMAND.get(tool)
    if command is None:
        raise RuntimeError("unknown tool: %s" % tool)
    return [binary, command, "--help"]


def _run_help(tool, binary):
    """One offline --help run through the host shim; the raw text or an error.

    A missing/unreadable binary is an explicit error naming the path (the dialog
    offers Retry only for this case)."""
    if not binary:
        raise BinaryError(
            "%s binary not found in the Tools Pack - set the tools pack on step 1"
            % tool
        )
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        raise BinaryError("%s binary is missing or not executable: %s" % (tool, binary))
    # The AppImage extraction (owner 12-15) is shared with the cache query;
    # a non-AppImage binary passes through untouched. The disk cache stays
    # keyed by the ORIGINAL pack binary identity, not the extracted tree.
    exe = umo_mods.extracted_binary(binary)
    argv = sandbox.host_command(
        _help_argv(tool, exe), cwd=os.path.dirname(exe)
    )
    try:
        run = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise BinaryError("%s binary is missing or not executable: %s" % (tool, binary))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("%s --help failed (%s): %s" % (tool, binary, exc))
    if run.returncode != 0:
        raise RuntimeError(
            "%s --help exited with code %d (%s)" % (tool, run.returncode, binary)
        )
    return run.stdout


def validate_whitelist(flags):
    """Every flag the app passes must exist in the fetched umo schema."""
    install = flags.get("install") or {}
    missing = sorted((set(UMO_DEFAULT_FLAGS) | set(UMO_DEFAULT_VALUES)) - set(install))
    if missing:
        raise RuntimeError(
            "upstream umo schema lacks these flags: "
            + ", ".join("--" + name for name in missing)
        )


def _configurator_usage():
    """The long names the configurator command builder actually passes."""
    from .settings import DEFAULT_FLAGS
    from .tools import EXE_FLAGS

    names = set(DEFAULT_FLAGS)
    names |= {value[2:] for value in EXE_FLAGS.values()}
    names |= {
        "beta", "mod-basedir", "openmw-cfg-out", "customization-files",
    }
    return names


def validate_configurator(flags):
    """The configurator builder's usage set must exist in the fetched help."""
    config = flags.get("config") or {}
    missing = sorted(_configurator_usage() - set(config))
    if missing:
        raise RuntimeError(
            "configurator --help lacks these flags: "
            + ", ".join("--" + name for name in missing)
        )


def shown_flags(tool):
    """The usage whitelist the dialog shows (settings owns the constants).

    configurator: the user switches (DEFAULT_FLAGS). umo: switches + values.
    Tool-path injectors and internal outputs are not user flags and stay out.
    """
    if tool == "umo":
        return set(UMO_DEFAULT_FLAGS) | set(UMO_DEFAULT_VALUES)
    return set(DEFAULT_FLAGS)


def empty_help_flags(flags, tool):
    """Shown flags whose joined help is empty (no upstream description).

    These stay VISIBLE in the dialog but disabled with a "no upstream help"
    tooltip, and are reported; never silently hidden. Returns sorted names.
    """
    sub = flags.get(_HELP_COMMAND[tool]) or {}
    return sorted(f for f in shown_flags(tool) if f in sub and not sub[f]["help"])


def _identity(binary):
    """(path, mtime_ns, size) of an executable file; None when unresolvable."""
    if not binary or not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return None
    try:
        st = os.stat(binary)
    except OSError:
        return None
    return binary, st.st_mtime_ns, st.st_size


def _validate(tool, grouped):
    if tool == "umo":
        validate_whitelist(grouped)
    else:
        validate_configurator(grouped)


def _load_disk(tool, binary):
    """The stored catalog while the binary keeps its path, mtime and size.

    None on any mismatch, unreadable cache or whitelist drift (an app update
    may use a flag the stored help lacks): the caller measures again. A file
    read plus one stat, cheap enough for the UI thread (owner 12-14).
    """
    identity = _identity(binary)
    if identity is None:
        return None
    try:
        entry = json.loads(TOOLS_FLAGS_FILE.read_text("utf-8"))[tool]
        if (entry["path"], entry["mtime_ns"], entry["size"]) != identity:
            return None
        grouped = entry["flags"]
        _validate(tool, grouped)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return None
    return grouped


def _store_disk(tool, identity, grouped):
    """Persist one tool's answer, keeping the other tool's entry."""
    try:
        store = json.loads(TOOLS_FLAGS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        store = {}
    if not isinstance(store, dict):
        store = {}
    store[tool] = {
        "path": identity[0],
        "mtime_ns": identity[1],
        "size": identity[2],
        "flags": grouped,
    }
    try:
        atomic_write_text(TOOLS_FLAGS_FILE, json.dumps(store))
    except OSError:
        pass


def cached(tool, binary=""):
    """The session flags for a tool, else the disk answer for this binary.

    None until the first successful read. A disk hit fills the session cache,
    so the rest of the process answers from memory. Without a binary path only
    the session is consulted.
    """
    if tool in _SESSION:
        return _SESSION[tool]
    grouped = _load_disk(tool, binary)
    if grouped is not None:
        _SESSION[tool] = grouped
    return grouped


def invalidate():
    """Drop the session flags after an in-app Tools Pack update: the next
    dialog open re-reads the NEW binaries' --help. The disk cache needs no
    clearing: it is keyed by binary path+mtime+size, so a replaced binary
    misses it on its own."""
    _SESSION.clear()


def read(tool, binary=""):
    """Flags of one tool, grouped under the subcommand the app calls.

    Runs the local --help ONCE per process (owner rework 12-13): the first
    successful read fills the session cache, later calls answer from it until
    restart. A warm app start answers from the binary-keyed disk cache instead
    of launching the tool (owner 12-14). A failed read is never cached, so
    Retry re-runs the binary. Failures raise RuntimeError with the short
    reason. `binary` is the dynamically resolved Tools Pack path (no PATH
    fallback, no hardcode).
    """
    hit = cached(tool, binary)
    if hit is not None:
        return hit
    flags = parse_help(_run_help(tool, binary))
    if not flags:
        raise RuntimeError("%s --help produced no parseable options (%s)" % (tool, binary))
    grouped = {_HELP_COMMAND[tool]: flags}
    _validate(tool, grouped)
    _SESSION[tool] = grouped
    identity = _identity(binary)
    if identity is not None:
        _store_disk(tool, identity, grouped)
    return grouped