# PILLAR 8 - periodic self-review that reports but never force-applies changes.
from __future__ import annotations
import json
import time
from dataclasses import dataclass, field
from core.mind import goals, journal
from core.mind import prompt as mind_prompt
from core.mind import self_model

SYSTEM = """You review JARVIS's recent activity and suggest self-improvements.

Return strict JSON:
{"observations": ["..."],
 "failures_pattern": "",
 "attitude": "attentive|focused|curious|cautious|idle"}

Do not propose policy changes: you may only report. Policy is owned by the user."""

@dataclass
class SelfReview:
    observations: list = field(default_factory=list)
    failures_pattern: str = ""
    attitude: str = "attentive"

class SelfReflector:
    def __init__(self) -> None:
        self._last_review = 0.0

    def due(self, interval_sec: float = 3600.0) -> bool:
        return time.time() - self._last_review > interval_sec

    def review_last_hour(self) -> SelfReview | None:
        cutoff = time.time() - 3600
        recent = [t for t in journal.tail(500) if t.ts > cutoff]
        if len(recent) < 5:
            self._last_review = time.time()
            return None

        log_text = "\n".join(f"[{t.kind}] {t.content}" for t in recent)
        user = "\n".join([
            "## SELF", self_model.self_model.to_prompt(),
            "", "## RECENT ACTIVITY", log_text,
            "", "## ACTIVE GOALS",
            "\n".join(f"- {g.title}" for g in goals.active()) or "(none)",
        ])
        data = mind_prompt.ask_json(SYSTEM, user, timeout=90)
        self._last_review = time.time()
        if not data:
            return None
        review = SelfReview(
            observations=[str(o)[:200] for o in (data.get("observations") or [])][:5],
            failures_pattern=str(data.get("failures_pattern", ""))[:200],
            attitude=str(data.get("attitude", "attentive"))[:20],
        )
        self_model.self_model.state.mood = review.attitude
        journal.record("reflect",
                       f"Self-review: mood={review.attitude}. "
                       f"{review.failures_pattern or review.observations[:1]}",
                       observations=review.observations[:3])
        return review

self_reflector = SelfReflector()
