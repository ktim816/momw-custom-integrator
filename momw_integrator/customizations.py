"""Read momw-customizations.toml: replace rules and remove* lists."""

import os
import tomllib

from .config import TOML_PATH
from .text import expand_home


def read_toml_text():
    """Return (raw TOML text, error). Never raises; "" when absent/unreadable."""
    if not TOML_PATH.exists():
        return "", None
    try:
        return TOML_PATH.read_text("utf-8"), None
    except Exception as exc:
        return "", str(exc)


def read_toml(text=None):
    """Return (document, error). Never raises.

    text, when given, is the caller's already-read raw TOML, so one run reads
    the file once and shares both the text (writer) and the document (readers).
    """
    if text is None:
        text, err = read_toml_text()
        if err:
            return {}, err
    try:
        return tomllib.loads(text), None
    except Exception as exc:
        return {}, str(exc)


def customizations(doc):
    return doc.get("Customizations", []) or []


def collect_removes(doc, list_name=None):
    """Return (removeData, removeContent, removeGroundcover, removeFallback)."""
    rd, rc, rg, rf = [], [], [], []
    for c in customizations(doc):
        if list_name and c.get("listName") != list_name:
            continue
        rd += list(c.get("removeData", []) or [])
        rc += list(c.get("removeContent", []) or [])
        rg += list(c.get("removeGroundcover", []) or [])
        rf += list(c.get("removeFallback", []) or [])
    return rd, rc, rg, rf


def load_replace_map(list_name, doc=None):
    """Map normalized dest path -> source name for one pack's block.

    doc, when given, is the caller's already-parsed TOML (one read per run).
    """
    if doc is None:
        doc, _err = read_toml()
    replace_map = {}
    for c in customizations(doc):
        if c.get("listName") != list_name:
            continue
        for rep in c.get("replace", []) or []:
            source, dest = rep.get("source"), rep.get("dest")
            if source and dest:
                replace_map[expand_home(dest)] = source
    return replace_map


def insert_tables(doc, list_name):
    """One pack's insert sub-tables in document order, both forms.

    Unlike preflight.content_inserts, anchor-less tables are kept (unresolved
    inserts carry a commented anchor) and blank/comment body lines keep their
    ordinals, so text surgery can address the exact physical line.
    """
    out = []
    for block in customizations(doc):
        if block.get("listName") != list_name:
            continue
        for ordinal, ins in enumerate(block.get("insert") or []):
            kind = "after" if "after" in ins else (
                "before" if "before" in ins else None
            )
            if "insertBlock" in ins:
                form, lines = "block", str(ins["insertBlock"]).splitlines()
            elif isinstance(ins.get("insert"), str):
                form, lines = "single", [ins["insert"]]
            else:
                form, lines = "other", []
            out.append(
                {
                    "ordinal": ordinal,
                    "form": form,
                    "kind": kind,
                    "anchor": ins.get(kind) if kind else None,
                    "lines": lines,
                }
            )
    return out


def apply_replacements(paths, replace_map):
    """Simulate replace: source becomes dest at the same position."""
    result = []
    replaced = set()
    for p in paths:
        p_norm = os.path.normpath(p)
        new_path = p
        for dest, source in replace_map.items():
            src_norm = expand_home(source)
            if p_norm == src_norm or p_norm.endswith(os.sep + src_norm):
                new_path = dest
                replaced.add(os.path.normpath(dest))
                break
        result.append(new_path)
    return result, replaced
