"""Comment markers for app-managed regions of momw-customizations.toml.

One grammar (owner 12-21, variant 1): momw:<role> <region>. BEGIN/END pairs
delimit app-owned regions that are regenerated wholesale; the item suffix
marks single managed removeContent lines (mixed ownership inside one array,
where a marker pair would be fragile to the owner re-sorting lines).

Readers also accept the legacy markers, so an existing file upgrades to the
new grammar on its first write; writers always emit the new one. Data-format
compatibility, not legacy code (contract: keep unless the owner decides).

This module is the ONE owner of every marker string; no other module may
inline a copy.
"""

import re

BEGIN_INSERTS = ("# momw:begin inserts"
                 " (managed by MOMW Custom Integrator, do not edit)")
END_INSERTS = "# momw:end inserts"
BEGIN_RELOCATION = "# momw:begin relocation"
END_RELOCATION = "# momw:end relocation"
RELOCATION_ITEM = "# momw:relocation"

LEGACY_INSERTS = "# --- AUTO-GENERATED INSERTS ---"
LEGACY_UNRESOLVED = "# --- UNRESOLVED INSERTS (MANUAL REVIEW REQUIRED) ---"
LEGACY_RELOCATION = "# momw-generated-relocation"

ITEM_SUFFIXES = (RELOCATION_ITEM, LEGACY_RELOCATION)


def region_span(text, begin, end):
    """(start, stop) char offsets of a whole begin/end region, markers included.

    Line-anchored exact match; stop points past the end-marker line (and its
    newline when present), so text[:start] + replacement + text[stop:] swaps
    the region in place and owner content after it survives. None when the
    pair is absent or the end marker never follows the begin marker.
    """
    b = re.search(r"^" + re.escape(begin) + r"[ \t]*$", text, re.M)
    if b is None:
        return None
    e = re.search(r"^" + re.escape(end) + r"[ \t]*$", text[b.end():], re.M)
    if e is None:
        return None
    stop = b.end() + e.end()
    if stop < len(text) and text[stop] == "\n":
        stop += 1
    return b.start(), stop
