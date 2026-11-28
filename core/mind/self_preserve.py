# PILLAR 9 - JARVIS protects its own resources.
from __future__ import annotations
import time
from collections import deque
from dataclasses import dataclass
from core.mind import journal

@dataclass
class Budget:
    llm_calls_hourly: int = 40
    actions_hourly: int = 20
    observations_hourly: int = 120
    llm_seconds_daily: float = 1800.0   # total local-model wall time per day

class SelfPreserver:
    def __init__(self, budget: Budget | None = None) -> None:
        self.budget = budget or Budget()
        self._llm: deque[float] = deque(maxlen=500)
        self._llm_time: deque[tuple[float, float]] = deque(maxlen=500)
        self._actions: deque[float] = deque(maxlen=500)

    @staticmethod
    def _within(times, seconds) -> list:
        cutoff = time.time() - seconds
        return [t for t in times if t > cutoff]

    def can_call_llm(self) -> tuple[bool, str]:
        if len(self._within(self._llm, 3600)) >= self.budget.llm_calls_hourly:
            return False, "local model hourly call cap reached"
        used = sum(d for ts, d in self._llm_time if ts > time.time() - 86400)
        if used >= self.budget.llm_seconds_daily:
            return False, "local model daily time cap reached"
        return True, ""

    def record_llm(self, duration_sec: float = 0.0) -> None:
        now = time.time()
        self._llm.append(now)
        if duration_sec:
            self._llm_time.append((now, duration_sec))

    def can_act(self) -> tuple[bool, str]:
        if len(self._within(self._actions, 3600)) >= self.budget.actions_hourly:
            return False, "action hourly cap reached"
        return True, ""

    def record_action(self) -> None:
        self._actions.append(time.time())

    def throttle_reason(self) -> str | None:
        ok, why = self.can_call_llm()
        if not ok:
            journal.record("observe", f"Self-throttling: {why}")
            return why
        return None

    def to_dict(self) -> dict:
        now = time.time()
        return {
            "llm_calls_last_hour": len(self._within(self._llm, 3600)),
            "llm_call_cap": self.budget.llm_calls_hourly,
            "actions_last_hour": len(self._within(self._actions, 3600)),
            "action_cap": self.budget.actions_hourly,
        }

preserver = SelfPreserver()
