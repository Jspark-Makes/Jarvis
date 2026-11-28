"""Stage only deterministic self-repairs; applying remains separately gated."""
from __future__ import annotations

from core.selfcheck import detector, diagnosis, fixer


def scan_and_stage_safe_repairs() -> tuple:
    """Scan without importing project modules and stage whitelisted fixes."""
    report = detector.detect(do_import=False)
    plans = diagnosis.diagnose(report)
    staged = []
    skipped = []

    for plan in plans:
        finding = plan.finding
        if (
            plan.strategy != "auto_safe"
            or finding.kind != "syntax"
            or "triple-quote" not in finding.fix_hint
        ):
            continue
        try:
            target = fixer.validate_source_path(detector.ROOT / finding.path)
            original = target.read_text(encoding="utf-8")
            proposal = fixer.stage_syntax_quote_fix(target, original)
            fixer.write_proposal(proposal)
            staged.append(proposal)
        except (OSError, UnicodeError, ValueError) as e:
            skipped.append(f"{finding.path}: {e}")

    return report, plans, staged, skipped
