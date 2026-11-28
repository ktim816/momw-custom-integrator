"""Read-only regression gate for the configurator outcome ladder (brief 08B).

Must FAIL before the fix and PASS after. Drives synthetic (code, error,
artifact_changed) through terminal.classify_outcome, deriving the log verdict
from run_log.configurator_ok exactly as gui/app.py does. Asserts the narrow
validator tolerance: validator-only AND a produced artifact -> ok; no artifact
-> fail; delta_plugin / Lumenaire fatals stay fail; cancel -> cancelled.

The validator phrase is taken from a real captured run, not guessed. Pure
logic, no user state, no X display required.

Run from the project root:
    python3 tools/check_outcome_ladder.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "momw_integrator" / "terminal.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

from momw_integrator import run_log  # noqa: E402
from momw_integrator.terminal import classify_outcome  # noqa: E402

FAILURES = []

# Mirrors scratch/validator-failure-real.log: the load order landed, then only
# the diagnostic validator complained and the configurator exited non-zero.
VALIDATOR_LOG = (
    "2026/11/28 16:43:53 ==== Welcome to MOMW Configurator v1.28\n"
    "2026/11/28 16:43:56 Writing mod list load order to openmw.cfg\n"
    "2026/11/28 16:43:56 Running: Delta Plugin\n"
    "2026/11/28 16:44:33 Running: Lumenaire\n"
    "2026/11/28 16:45:06 Running: OpenMW-Validator\n"
    "2026/11/28 16:45:09 There was an error running OpenMW-Validator\n"
    "2026/11/28 16:45:09 exit status 1\n"
)
DELTA_LOG = (
    "2026/11/28 16:43:56 Writing mod list load order to openmw.cfg\n"
    "2026/11/28 16:43:56 Running: Delta Plugin\n"
    "2026/11/28 16:44:33 There was an error running Delta Plugin\n"
    "2026/11/28 16:44:33 exit status 1\n"
)
LUMENAIRE_LOG = (
    "2026/11/28 16:43:56 Writing mod list load order to openmw.cfg\n"
    "2026/11/28 16:44:33 Running: Lumenaire\n"
    "2026/11/28 16:44:40 There was an error running Lumenaire\n"
    "2026/11/28 16:44:40 duplicate content entry\n"
)
NO_CFG_LOG = (
    "2026/11/28 16:43:53 ==== Welcome to MOMW Configurator v1.28\n"
    "2026/11/28 16:45:09 There was an error running OpenMW-Validator\n"
)


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def outcome(log, code, artifact_changed, error=""):
    verdict = run_log.configurator_ok(log)
    return classify_outcome(
        "Rebuild Config test-pack", code, error, artifact_changed, False, verdict
    )[0]


def main():
    print("=== narrow validator tolerance")
    check(
        "validator-only + produced artifact -> ok",
        outcome(VALIDATOR_LOG, 1, True) == "ok",
    )
    check(
        "validator-only without artifact -> fail",
        outcome(VALIDATOR_LOG, 1, False) == "fail",
    )
    check(
        "validator error but no load-order line -> fail",
        outcome(NO_CFG_LOG, 1, False) == "fail",
    )

    print("=== real fatals stay failures even when the cfg landed")
    check("delta_plugin + artifact -> fail", outcome(DELTA_LOG, 1, True) == "fail")
    check("delta_plugin, no artifact -> fail", outcome(DELTA_LOG, 1, False) == "fail")
    check("Lumenaire + artifact -> fail", outcome(LUMENAIRE_LOG, 1, True) == "fail")
    check(
        "Lumenaire duplicate content -> fail",
        outcome(LUMENAIRE_LOG, 1, False) == "fail",
    )

    print("=== clean run and cancellation")
    check("exit 0 -> ok", outcome(VALIDATOR_LOG, 0, True) == "ok")
    check("cancel (130) -> cancelled", outcome("", 130, False) == "cancelled")

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all outcome-ladder checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
