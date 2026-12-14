"""Pack card tips, source label and OpenMW hint helpers (brief 01 B).

Split out of gui/screens/packs.py; packs.py re-exports these for its
external consumers.
"""


REBUILD_TIP = (
    "With the flags you choose: capture the clean pack order using "
    "--no-customizations. openmw.cfg is left without customizations; Rebuild "
    "Config on step 3 reapplies momw-customizations.toml. Afterwards Next "
    "returns."
)


SYNC_SUFFIX = (
    " The selection is out of sync with openmw.cfg - this rebuild also "
    "unblocks Apply, Adapt and Sort."
)


VERSION_DEBT_TIP = (
    "Run Update on the pack card first: the active source's "
    "(version, items) pair differs from the recorded one. The disk must "
    "match the source before Refresh Baseline or Rebuild Config."
)


VERSION_UNKNOWN_TIP = (
    "The active source's version pair is unknown - nothing valid is cached. "
    "Run Check for updates, then Update on the pack card."
)


CHECKING_VERSION_TIP = "Checking version..."


CHECK_TIP = (
    "Fetch list names, descriptions, mod counts and the shared list "
    "version from the MOMW GitLab repository now, ignoring the cache"
)


RETRY_TIP = "Fetch the list index from the MOMW GitLab repository again"


def source_name(app):
    """Display name of the active list source (the toggle owns the branch)."""
    return "Beta" if app.settings["use_beta_site"] else "Release"


def openmw_block_tip(app):
    return "The %s source requires a newer OpenMW - see the bar above." % source_name(app)


def openmw_pending_tip(app):
    return "Checking the OpenMW version required by the %s source..." % source_name(app)


def unknown_reason(app, pack):
    """GUI wording for an unknown verdict (the API stays a pure cache fn).

    A version/catalog job in flight reads "Checking version..." - the brief-29
    badge vocabulary, so card and nav agree; with no job and no cache it is a
    true unknown with the reason and the Check-for-updates retry. The block
    itself is unchanged: unknown holds the gate either way.
    """
    state = getattr(app, "_version_state", {}).get(pack) or {}
    if getattr(app, "_catalog_busy", False) or state.get("status") == "fetching":
        return CHECKING_VERSION_TIP
    return VERSION_UNKNOWN_TIP
