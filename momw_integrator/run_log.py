"""Classify a tool's terminal output when its exit code alone is misleading.

Both tools exit non-zero for reasons that are not failures of the work: umo when
a single mod cannot be synced although everything else is current, and the
configurator when OpenMW-Validator reports findings after the config was already
written. The phrases below come from the upstream sources, not from guesswork.

momw-configurator writes the load order, then runs tooling; every tool failure
ends in log.Fatalln, so the final "MOMW Configurator completed" line is absent on
a validator finding. Only the validator is purely diagnostic - Delta Plugin,
GoCoverify, Lumenaire and the INI importer all produce something the load order
depends on, so their failure must stay a failure.
"""

UMO_CURRENT = "all mods already installed and up to date"

CFG_WRITTEN = "writing mod list load order to openmw.cfg"
CFG_VALIDATOR = "there was an error running openmw-validator"
CFG_COMPLETED = "momw configurator completed:"

# Anything else that went wrong means the config is not usable.
CFG_FATALS = (
    "errors were encountered while handling customizations",
    "there was an error running delta plugin",
    "there was an error running gocoverify",
    "there was an error running lumenaire",
    "there was an error running openmw navmeshtool",
    "there was an error running openmw ini importer",
    "there was a problem",
)


def umo_current(text):
    """Status phrase when umo verified everything and had nothing to write."""
    return "already up to date." if UMO_CURRENT in (text or "").lower() else ""


def configurator_ok(text):
    """Status phrase when the config landed and only the validator complained."""
    low = (text or "").lower()
    if CFG_WRITTEN not in low:
        return ""
    for marker in CFG_FATALS:
        if marker in low:
            return ""
    if CFG_COMPLETED in low:
        return "completed with warnings."
    if CFG_VALIDATOR in low:
        return "completed with warnings - validator findings only."
    return ""
