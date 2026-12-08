"""Syntax colour schemes for the TOML preview (brief 43).

Application data: role -> colour per scheme, each scheme carrying a light and
a dark family variant. The offered family is chosen by MEASURED theme
luminance (WCAG relative luminance of theme_bg_color, threshold 0.5), never by
theme name. Every role keeps a WCAG contrast >= 4.5 against the preview
background (theme_base_color); syntax roles also against the insert band and
the delete foreground against the delete band, under its family's owner
theme; check_toml_preview measures this live, check_theme_tokens
whitelists these literals as the sanctioned palette exception.
"""

ROLES = ("comment", "heading", "key", "string", "punct", "insert", "delete")

# WCAG relative luminance at or above this reads as a light theme. Measured
# owner themes: Mint-X-Grey bg 0.6724, Mint-Y-Dark-Grey bg 0.0277.
LIGHT_LUMINANCE = 0.5

# Share of the band hue mixed into theme_base_color for the inserted/removed
# line bands (same precedent as theme.ROW_TINT). Small enough that every
# syntax role keeps >= 4.5 on the insert band and the delete foreground on
# the delete band under both owner themes.
BAND_MIX = 0.08

DEFAULT_SCHEME = "Classic"

INDENTS = {
    "2": "  ", "4": "    ", "8": "        ",
    "2tab": "\t\t", "4tab": "\t\t\t\t", "8tab": "\t" * 8,
}
DEFAULT_INDENT = "2"

SCHEMES = {
    "Classic": {
        "light": {
            "comment": "#57606a", "heading": "#6f42c1", "key": "#005cc5",
            "string": "#15692e", "punct": "#24292e", "insert": "#15692e",
            "delete": "#b31d28",
        },
        "dark": {
            "comment": "#a6b0ba", "heading": "#d2a8ff", "key": "#79c0ff",
            "string": "#7ee787", "punct": "#c9d1d9", "insert": "#7ee787",
            "delete": "#ffa198",
        },
    },
    "Vivid": {
        "light": {
            "comment": "#5c5c5c", "heading": "#ad1457", "key": "#0b5cad",
            "string": "#256b29", "punct": "#37474f", "insert": "#256b29",
            "delete": "#c62828",
        },
        "dark": {
            "comment": "#a6accd", "heading": "#ff79c6", "key": "#82aaff",
            "string": "#c3e88d", "punct": "#d6deeb", "insert": "#c3e88d",
            "delete": "#ff8fa5",
        },
    },
}


def luminance(rgb):
    """WCAG relative luminance of an (r, g, b) triple of 0..1 floats."""
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two (r, g, b) triples of 0..1 floats."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def family(bg_luminance):
    return "light" if bg_luminance >= LIGHT_LUMINANCE else "dark"


def offered(fam):
    """Scheme names carrying a variant of this family, in data order."""
    return [name for name, variants in SCHEMES.items() if fam in variants]


def resolve(name, fam):
    """Deterministic selection: keep the name when its variant exists in the
    new family, otherwise fall back to the family default."""
    if name in SCHEMES and fam in SCHEMES[name]:
        return name
    return DEFAULT_SCHEME
