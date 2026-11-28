# PILLAR 2 - JARVIS knowledge of its own capabilities and state.
from __future__ import annotations
import time
from dataclasses import dataclass, field

@dataclass
class Capability:
    name: str
    category: str
    success_count: int = 0
    failure_count: int = 0
    avg_latency_ms: float = 0.0
    last_used: float = 0.0
    @property
    def uses(self) -> int:
        return self.success_count + self.failure_count
    @property
    def success_rate(self) -> float:
        return self.success_count / self.uses if self.uses else 0.0

@dataclass
class SelfState:
    version: str = "2.0"
    thoughts: int = 0
    actions: int = 0
    failed: int = 0
    llm_calls: int = 0
    observations: int = 0
    mood: str = "attentive"
    capabilities: dict = field(default_factory=dict)

_KNOWN = [
    ("tasks.create", "tasks"), ("tasks.update", "tasks"), ("tasks.list", "tasks"),
    ("memory.remember", "memory"), ("memory.recall", "memory"),
    ("reminders.create", "schedule"), ("calendar.read", "schedule"),
    ("notify.speak", "comm"), ("send_message", "comm"),
    ("system.snapshot", "system"), ("goal.create", "mind"),
]

class SelfModel:
    def __init__(self) -> None:
        self._start = time.time()
        self.state = SelfState()
        for name, category in _KNOWN:
            self.state.capabilities[name] = Capability(name, category)

    def record_use(self, tool: str, success: bool, latency_ms: float = 0.0) -> None:
        cap = self.state.capabilities.setdefault(tool, Capability(tool, "dynamic"))
        if success:
            cap.success_count += 1
        else:
            cap.failure_count += 1
        n = cap.uses
        cap.avg_latency_ms = (cap.avg_latency_ms * (n - 1) + latency_ms) / n if n > 1 else latency_ms
        cap.last_used = time.time()
        self.state.actions += 1
        if not success:
            self.state.failed += 1

    def record_thought(self) -> None:
        self.state.thoughts += 1

    def record_observation(self) -> None:
        self.state.observations += 1

    def record_llm_call(self) -> None:
        self.state.llm_calls += 1

    def confidence(self, capability: str) -> float:
        cap = self.state.capabilities.get(capability)
        if not cap:
            return 0.0
        return 0.5 if cap.uses < 3 else cap.success_rate

    def uptime_hours(self) -> float:
        return (time.time() - self._start) / 3600

    def to_prompt(self) -> str:
        s = self.state
        lines = [
            f"Uptime {self.uptime_hours():.2f}h · thoughts {s.thoughts} · "
            f"observations {s.observations} · actions {s.actions} ({s.failed} failed)",
            f"Local model calls: {s.llm_calls}. Mood: {s.mood}.",
        ]
        rated = [c for c in s.capabilities.values() if c.uses > 0]
        if rated:
            lines.append("Track record: " + ", ".join(
                f"{c.name} {c.success_rate:.0%} ({c.uses})" for c in sorted(rated, key=lambda x: x.name)[:8]
            ))
        else:
            lines.append("Track record: no actions taken yet this session.")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "version": self.state.version,
            "uptime_hours": round(self.uptime_hours(), 2),
            "thoughts": self.state.thoughts,
            "observations": self.state.observations,
            "actions": self.state.actions,
            "failed": self.state.failed,
            "llm_calls": self.state.llm_calls,
            "mood": self.state.mood,
            "capabilities": [
                {"name": c.name, "category": c.category, "uses": c.uses,
                 "success_rate": round(c.success_rate, 3)}
                for c in sorted(self.state.capabilities.values(), key=lambda x: x.name)
            ],
        }

self_model = SelfModel()
