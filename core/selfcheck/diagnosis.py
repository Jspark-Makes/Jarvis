# Read-only. Classifies each finding and decides what kind of fix applies.
# Never touches source - produces a plan.
#
# The strategy is the safety decision, and it is made here, once, rather than at
# the call site: auto_safe is only ever used for transformations that are
# deterministic and provably behavior-preserving. Everything that could change
# what the code does - refactors, deletions, import rewrites - is "manual".
from __future__ import annotations

from dataclasses import dataclass

from core.selfcheck.detector import Finding, Report

# Strategies:
#   auto_safe     - a deterministic, behavior-preserving rewrite is possible
#   propose_patch - a code-level patch is needed; stage it for review
#   manual        - too risky or too semantic; needs a human decision

# Kinds whose fix changes behavior or is irreversible. Never auto-applied.
NEVER_AUTO_KINDS = {
    "hotspot",   # refactors change behavior
    "size",      # same
    "import",    # fix usually means installing a package or a real code change
    "orphan",    # deleting files is irreversible
}


@dataclass
class FixPlan:
    finding: Finding
    strategy: str
    reason: str


def classify(finding: Finding) -> FixPlan:
    if finding.kind == "syntax" and "triple-quote" in finding.fix_hint:
        return FixPlan(
            finding, "auto_safe",
            "docstring quote mismatch is deterministic to repair",
        )
    if finding.kind in NEVER_AUTO_KINDS:
        return FixPlan(
            finding, "manual",
            f"{finding.kind} fixes change behavior or are irreversible; "
            f"require human review",
        )
    if finding.kind == "syntax":
        return FixPlan(
            finding, "propose_patch",
            "syntax error needs a code-level patch",
        )
    if finding.kind == "todo":
        return FixPlan(
            finding, "manual",
            "resolving a TODO is a design decision",
        )
    return FixPlan(finding, "manual", "unclassified - inspect manually")


def diagnose(rep: Report) -> list:
    """Attach a strategy to every finding. Read-only."""
    return [classify(f) for f in rep.findings]
