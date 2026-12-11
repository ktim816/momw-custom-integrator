"""Current CLI flags of momw-configurator and umo, read from their repositories.

Neither project publishes a flags endpoint, but both keep a machine-readable
declaration in the tree: the configurator checks in a generated fish completions
file, and umo declares every option as a typer.Option in src/args.py. The READMEs
are deliberately not used - they lag behind the source (umo's install has options
the README never lists, and one short form differs).

Storage (brief 54): session-only, never on disk. The parsed flags live in a
process-level dict; opening a flags dialog fetches once when the session is
cold, the refresh button forces one fetch. Startup and the catalog auto-check
never fetch flags. Transport is the unified GraphQL client (one query per
fetch, its own FLAGS_BUDGET) with the REST raw endpoint as fallback; a failure
is an explicit error, never a silent stale.

The umo dialog offers only the flags the app actually passes (the usage
whitelist owned by settings: UMO_DEFAULT_FLAGS + UMO_DEFAULT_VALUES); every
whitelisted name must exist in the fetched upstream schema, a missing one is
an explicit upstream-drift error.
"""

import ast
import shlex
import urllib.error
import urllib.parse

from . import momw_api
from .settings import UMO_DEFAULT_FLAGS, UMO_DEFAULT_VALUES

SOURCES = {
    "configurator": {
        "project": "modding-openmw/momw-configurator",
        "path": "cli/momw-configurator.fish",
    },
    "umo": {"project": "modding-openmw/umo", "path": "src/args.py"},
}

# Session-only parse results, keyed by tool. Nothing here survives a restart
# and nothing is written to momw_api.json (brief 54).
_SESSION = {}

# Fish marks value-taking options inconsistently, so the shape is decided by name.
_VALUE_NAMES = {
    "cfg",
    "momw-url",
    "customization-files",
    "portable-dir",
    "morrowind-ini",
    "mod-basedir",
    "morrowind-datafiles",
    "cell",
    "exe",
    "out",
    "exe-name",
}
_VALUE_SUFFIXES = (
    "-exe",
    "-out",
    "-from",
    "-dir",
    "-ini",
    "-basedir",
    "-datafiles",
    "-files",
    "-url",
)


def _is_switch(name):
    return not (name in _VALUE_NAMES or name.endswith(_VALUE_SUFFIXES))


def _rest_url(tool, ref="master"):
    spec = SOURCES[tool]
    return "https://gitlab.com/api/v4/projects/%s/repository/files/%s/raw?ref=%s" % (
        urllib.parse.quote(spec["project"], safe=""),
        urllib.parse.quote(spec["path"], safe=""),
        ref,
    )


def _fetch_body(tool, ref="master"):
    """One source file: ONE GraphQL query on the flags budget, REST fallback.

    The unified client addresses the tool's repository by fullPath; a GraphQL
    refusal or a missing node falls back to the raw REST endpoint. A failed
    fetch raises RuntimeError with the short reason - never a cached stale.
    """
    spec = SOURCES[tool]
    try:
        with momw_api.flags_budget():
            repo = momw_api._repo(
                ref, [("src", [spec["path"]], True)], project=spec["project"]
            )
        nodes = (repo.get("src") or {}).get("nodes") or []
        body = nodes[0].get("rawTextBlob") if nodes else None
        if body is None:
            raise momw_api.ApiError("flags source absent: %s" % spec["path"])
        return body
    except (momw_api.ApiError, urllib.error.URLError, OSError):
        try:
            return momw_api._fetch_text(_rest_url(tool, ref))
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as rest_exc:
            raise RuntimeError(momw_api.brief_error(rest_exc)) from rest_exc


def validate_whitelist(flags):
    """Every flag the app passes must exist in the fetched umo schema.

    The whitelist is the usage set owned by settings (the install command
    builders filter through the same constants); a name missing upstream is
    an explicit drift error, never a silently dropped toggle.
    """
    install = flags.get("install") or {}
    missing = sorted((set(UMO_DEFAULT_FLAGS) | set(UMO_DEFAULT_VALUES)) - set(install))
    if missing:
        raise RuntimeError(
            "upstream umo schema lacks flag(s): "
            + ", ".join("--" + name for name in missing)
        )


def _fish_options(line):
    """Turn one `complete ...` line into a dict of its long options."""
    try:
        parts = shlex.split(line)
    except ValueError:
        return {}
    opts = {}
    i = 1
    while i < len(parts):
        token = parts[i]
        if token.startswith("--"):
            if i + 1 < len(parts) and not parts[i + 1].startswith("--"):
                opts[token] = parts[i + 1]
                i += 2
                continue
            opts[token] = True
        i += 1
    return opts


def parse_fish(text):
    """{command: {flag: {short, help, switch}}} from the completions file."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("complete "):
            continue
        opts = _fish_options(line)
        name = opts.get("--long-option")
        if not isinstance(name, str):
            continue
        condition = opts.get("--condition") or ""
        command = ""
        marker = "__fish_seen_subcommand_from "
        if marker in condition:
            tail = condition.split(marker, 1)[1]
            word = tail.split(";")[0].strip().split()[0] if tail.strip() else ""
            if word and not word.startswith("$"):
                command = word
        out.setdefault(command, {})[name] = {
            "short": opts.get("--short-option") or "",
            "help": opts.get("--description") or "",
            "switch": _is_switch(name),
        }
    return out


def _const(node):
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


def parse_typer(text):
    """{command: {flag: {short, help, switch}}} from umo's args.py.

    Read with ast rather than regex: the bool annotation is what separates a
    switch from an option that takes a value, and implicit string concatenation
    in help texts is folded by the parser for free.
    """
    out = {}
    for node in ast.parse(text).body:
        if not isinstance(node, ast.FunctionDef):
            continue
        group = command = None
        explicit = None
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                continue
            if dec.func.attr not in ("command", "callback"):
                continue
            owner = getattr(dec.func.value, "id", "")
            group = "" if owner == "app" else owner.split("_")[0]
            if dec.args:
                explicit = _const(dec.args[0])
            command = explicit or node.name.replace("_", "-")
            if dec.func.attr == "callback":
                command = ""
        if command is None:
            continue
        pos = node.args.args
        defaults = node.args.defaults
        offset = len(pos) - len(defaults)
        pairs = [(pos[offset + i], defaults[i]) for i in range(len(defaults))]
        pairs += list(zip(node.args.kwonlyargs, node.args.kw_defaults))
        flags = {}
        for arg, default in pairs:
            if not (
                isinstance(default, ast.Call)
                and getattr(default.func, "attr", "") == "Option"
            ):
                continue
            longs, shorts = [], []
            for item in default.args:
                text_value = _const(item)
                if not text_value:
                    continue
                if text_value.startswith("--"):
                    longs.append(text_value[2:])
                elif text_value.startswith("-"):
                    shorts.append(text_value[1:])
            if not longs:
                continue
            help_text = ""
            for kw in default.keywords:
                if kw.arg == "help":
                    help_text = _const(kw.value) or ""
            is_bool = getattr(arg.annotation, "id", "") == "bool"
            for long in longs:
                flags[long] = {
                    "short": shorts[0] if shorts else "",
                    "help": help_text,
                    "switch": is_bool,
                }
        key = ("%s %s" % (group, command)).strip()
        out.setdefault(key, {}).update(flags)
    return out


def read(tool, force=False):
    """Flags of one tool, grouped by subcommand; session-cached.

    A warm session answers without a request; a cold one (or force) issues
    exactly one fetch. Failures raise RuntimeError with the short reason.
    """
    if not force and tool in _SESSION:
        return _SESSION[tool]
    body = _fetch_body(tool)
    flags = parse_fish(body) if tool == "configurator" else parse_typer(body)
    if tool == "umo":
        validate_whitelist(flags)
    _SESSION[tool] = flags
    return flags


def cached(tool):
    """Session flags only; None until a fetch has stored them.

    Opening a modal on a warm session never touches the network; None means
    absent (the dialog shows its loader and fetches once).
    """
    return _SESSION.get(tool)