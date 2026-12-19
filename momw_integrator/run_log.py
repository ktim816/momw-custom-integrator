"""Session warnings raised by the sort engine.

The pipeline drains them into SortResult.warnings so the GUI can show them;
a print to stdout would be invisible in the app (brief 01). Terminal-job
outcomes are the user's verdict (Continue/Stop), not log classification.
"""

_WARNINGS = []


def warn(message):
    """Record an English sort warning for the current run."""
    _WARNINGS.append(message)


def pop_warnings():
    """Return and clear the warnings accumulated since the last drain."""
    out = list(_WARNINGS)
    _WARNINGS.clear()
    return out
