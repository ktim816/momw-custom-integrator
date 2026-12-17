"""Immediate lint of mlox rule text: structure plus cache-based semantics.

Structural checks always run. Semantic checks (unknown plugin / unmatched data
path) run only against the caches the caller supplies: a formed baseline, a
formed custom scan cache, or both. No cache means no semantic claims - the
editor never triggers a scan or a baseline capture to feed this module.
"""

import os

from .custom_scan import PLUGIN_EXT
from .mlox_rules import resolve_pattern
from .text import expand_home

# .omwscripts is a script file, not a plugin (owner 12-13); the mlox input
# excludes it, so a rule naming one can never match.
PLUGIN_EXTS = PLUGIN_EXT - {".omwscripts"}

# Directive census of the live shared rules plus the tail bias, in display
# case and cycle order; the editor's completion pool aliases these tuples.
# Expression headers ([ALL ...], [DESC /re/ ...]) carry nested conditions;
# only their bracket balance is checked, never their inner grammar.
PLUGIN_DIRECTIVES = (
    "Order", "NearEnd", "NearStart", "Conflict", "Requires", "Patch",
    "Note", "Version", "ALL", "ANY", "NOT", "DESC", "VER", "SIZE", "Official",
)
DATA_DIRECTIVES = ("Order", "NearEnd", "NearStart", "Note")
_PLUGIN_LOWER = frozenset(d.lower() for d in PLUGIN_DIRECTIVES)
_DATA_LOWER = frozenset(d.lower() for d in DATA_DIRECTIVES)
# Directives whose entries are plain names/paths; the rest take free text or
# expressions and get no entry checks.
ENTRY_DIRECTIVES = {"order", "nearend", "nearstart", "conflict", "requires", "patch"}
# Data rules read only the ordering groups; [Note] is documentation prose
# (owner 12-18, mlox guidelines), never entries.
DATA_ENTRY_DIRECTIVES = {"order", "nearend", "nearstart"}
# Nested expression headers continue the enclosing section instead of opening
# a new one, so section tracking keeps the outer group under them.
EXPRESSION_DIRECTIVES = _PLUGIN_LOWER - ENTRY_DIRECTIVES - {"note", "version"}


def _diag(line, col, end, severity, message):
    return {
        "line": line,
        "col": col,
        "end": end,
        "severity": severity,
        "message": message,
        "source": "Lint",
    }


def lint(text, is_data, plugins=None, paths=None):
    """Diagnostics for one rule file's text; line/col are 0-based.

    plugins/paths are the known raw names / absolute data paths from the
    formed caches; None or empty disables the matching semantic check.
    """
    out = []
    known_p = list(plugins) if plugins else []
    lower_p = {p.lower() for p in known_p}
    known_d = [os.path.normpath(p) for p in (paths or [])]
    set_d = set(known_d)
    allowed = _DATA_LOWER if is_data else _PLUGIN_LOWER
    directive = None

    for i, raw in enumerate(text.splitlines()):
        line = raw.split(";", 1)[0].strip()
        if not line or line.startswith("@"):
            continue
        lead = len(raw) - len(raw.lstrip())
        col, end = lead, lead + len(line)

        if line.startswith("["):
            if line.count("[") != line.count("]"):
                out.append(_diag(i, col, end, "error", "Unclosed bracket"))
            body = line[1:]
            word = body.split(None, 1)[0].rstrip("]") if body.split() else ""
            name = word.lower()
            if not name:
                out.append(_diag(i, col, end, "error", "Empty directive"))
            elif name not in allowed:
                if is_data:
                    out.append(_diag(
                        i, col, end, "warning",
                        "[%s] is not read by the data path engine" % word,
                    ))
                else:
                    out.append(_diag(
                        i, col, end, "error", "Unknown directive [%s]" % word
                    ))
            directive = name
            continue

        if directive is None:
            out.append(_diag(i, col, end, "warning", "Entry outside any section"))
            continue
        if directive not in ENTRY_DIRECTIVES:
            continue

        # Entries are whole lines: plugin names and data paths contain spaces.
        token = line
        if is_data:
            path = expand_home(token.strip('"').strip("'"))
            wild = "*" in path or "?" in path or "<VER>" in path
            if not os.path.isabs(path) and not wild:
                out.append(_diag(
                    i, col, end, "error",
                    "Data rule expects a full path (or a wildcard)",
                ))
                continue
            if known_d:
                norm = os.path.normpath(path)
                hit = norm in set_d or (
                    wild and resolve_pattern(norm, known_d)
                )
                if not hit:
                    out.append(_diag(
                        i, col, end, "warning", "Matches no known data path"
                    ))
        else:
            ext = os.path.splitext(token)[1].lower()
            wild = "*" in token or "?" in token or "<VER>" in token
            if ext == ".omwscripts":
                out.append(_diag(
                    i, col, end, "warning", ".omwscripts is a script, not a plugin"
                ))
            elif ext not in PLUGIN_EXTS and not wild:
                out.append(_diag(
                    i, col, end, "error",
                    "Not a plugin file name (.esp/.esm/.omwaddon/.omwgame)",
                ))
            if known_p and (ext in PLUGIN_EXTS or wild):
                if wild:
                    hit = bool(resolve_pattern(token, known_p))
                else:
                    hit = token.lower() in lower_p
                if not hit:
                    out.append(_diag(
                        i, col, end, "warning", "Not in the current load order"
                    ))
    return out
