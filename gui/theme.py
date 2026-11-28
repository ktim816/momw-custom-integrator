"""Backwards-compatible shim. The palette lives in momw_integrator.theme.

Both import paths point at the same dict object, so `from gui.theme import C`
in the screens and `from momw_integrator import theme` in app.py stay in sync.
"""

from momw_integrator.theme import C, init  # noqa: F401
