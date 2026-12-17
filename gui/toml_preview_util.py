"""TOML preview pure helpers: pack spans, colour and band math (brief 01 B)."""
import re

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk


def _pack_spans(lines):
    """(listName, lo, hi) per [[Customizations]] block, in file order. hi is
    the next plain heading (or len); a block without a listName yields None.
    The single span source for the generation marks and the pack selector."""
    heads = [i for i, line in enumerate(lines)
             if re.match(r"^\[\[Customizations\]\][ \t]*$", line)]
    out = []
    for k, lo in enumerate(heads):
        hi = heads[k + 1] if k + 1 < len(heads) else len(lines)
        name = None
        for j in range(lo + 1, hi):
            m = re.match(r"\s*listName\s*=\s*[\"']([^\"']+)", lines[j])
            if m:
                name = m.group(1)
                break
        out.append((name, lo, hi))
    return out


def _hex(r, g, b):
    return "#%02x%02x%02x" % (
        max(0, min(255, round(r * 255))),
        max(0, min(255, round(g * 255))),
        max(0, min(255, round(b * 255))),
    )


def line_body(buf, i):
    """Line text without the diff prefix."""
    it = buf.get_iter_at_line(i)
    en = it.copy()
    en.forward_to_line_end()
    t = buf.get_text(it, en, False)
    return t[3:] if t[1:2] in (" ", "+", "-") else t


def _rgb(hexstr):
    c = Gdk.RGBA()
    c.parse(hexstr)
    return (c.red, c.green, c.blue)


def _band(base, hue_hex, fraction):
    hue = Gdk.RGBA()
    hue.parse(hue_hex)
    return _hex(
        base.red + (hue.red - base.red) * fraction,
        base.green + (hue.green - base.green) * fraction,
        base.blue + (hue.blue - base.blue) * fraction,
    )
