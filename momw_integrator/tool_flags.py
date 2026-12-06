"""Current CLI flags of momw-configurator and umo, read from their repositories.

Neither project publishes a flags endpoint, but both keep a machine-readable
declaration in the tree: the configurator checks in a generated fish completions
file, and umo declares every option as a typer.Option in src/args.py. The READMEs
are deliberately not used - they lag behind the source (umo's install has options
the README never lists, and one short form differs).
"""

import ast
import gzip
import json
import shlex
import urllib.error
import urllib.parse
import urllib.request

API = "https://gitlab.com/api/v4/projects/%d/repository/files/%s/raw?ref=%s"

SOURCES = {
    "configurator": {"project": 62352802, "path": "cli/momw-configurator.fish"},
    "umo": {"project": 59048515, "path": "src/args.py"},
}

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


def _raw(tool, force=False, ref="master"):
    """Fetch one source file, parse it, cache the parsed flags - not the source.

    The cache holds the parse result, so a modal open never re-parses a body
    and a stale (body-bearing) entry is refetched once and rewritten small.
    """
    from momw_integrator import momw_api

    spec = SOURCES[tool]
    url = API % (spec["project"], urllib.parse.quote(spec["path"], safe=""), ref)
    raw = momw_api._read_cache()
    entry = raw.get(url) or {}
    valid = entry.get("schema") == momw_api.SCHEMA and "flags" in entry
    if not force and valid:
        return entry["flags"]
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "momw-custom-integrator",
            "Accept-Encoding": "gzip",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            payload = reply.read()
            if reply.headers.get("Content-Encoding") == "gzip":
                payload = gzip.decompress(payload)
            body = payload.decode("utf-8", "replace")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        if valid:
            return entry["flags"]
        raise RuntimeError("%s: %s" % (url, exc)) from exc
    flags = parse_fish(body) if tool == "configurator" else parse_typer(body)
    raw[url] = {"schema": momw_api.SCHEMA, "flags": flags}
    momw_api._write_cache(raw)
    return flags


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
    """Flags of one tool, grouped by subcommand."""
    return _raw(tool, force=force)


def refresh(force=True, progress=None):
    """Both tools at once; failures are reported, not raised, so one bad source
    does not cancel the other."""
    result = {}
    for index, tool in enumerate(SOURCES, 1):
        if progress:
            progress(index, len(SOURCES), tool)
        try:
            result[tool] = read(tool, force=force)
        except RuntimeError as exc:
            result[tool] = {"error": str(exc)}
    return result


def switches(tool, command, force=False):
    """Only the on/off flags of one subcommand, in source order."""
    data = read(tool, force=force)
    return {
        name: info["help"]
        for name, info in (data.get(command) or {}).items()
        if info["switch"]
    }


def cached(tool):
    """Flags from the cache only; None until a fetch has stored them.

    Opening a modal must never touch the network, so this reads the parsed
    flags already stored. None means absent or stale (the dialog shows its
    loader and fetches); a valid entry returns its flags dict, possibly empty.
    """
    from momw_integrator import momw_api

    spec = SOURCES[tool]
    url = API % (spec["project"], urllib.parse.quote(spec["path"], safe=""), "master")
    entry = momw_api._read_cache().get(url) or {}
    if entry.get("schema") != momw_api.SCHEMA or "flags" not in entry:
        return None
    return entry["flags"]


if __name__ == "__main__":
    print(json.dumps(refresh(), indent=2, ensure_ascii=False)[:4000])
