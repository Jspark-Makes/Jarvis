# PILLAR 6 - turn repeated successes into reusable skills.
from __future__ import annotations
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.paths import data_path

SKILLS_PATH = data_path("data", "mind", "skills.json")
SKILLS_PATH.parent.mkdir(parents=True, exist_ok=True)
_lock = threading.RLock()

@dataclass
class Skill:
    name: str
    trigger_pattern: str
    steps: list = field(default_factory=list)
    success_count: int = 0
    failure_count: int = 0
    created_at: float = 0.0

class SkillLibrary:
    def __init__(self) -> None:
        self.skills: dict[str, Skill] = {}
        self._load()

    def _load(self) -> None:
        if not SKILLS_PATH.exists():
            return
        try:
            data = json.loads(SKILLS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
        for name, payload in (data or {}).items():
            try:
                self.skills[name] = Skill(**payload)
            except Exception:
                continue

    def _save(self) -> None:
        try:
            SKILLS_PATH.write_text(
                json.dumps({n: s.__dict__ for n, s in self.skills.items()}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def record_success(self, name: str, steps: list, trigger: str) -> None:
        with _lock:
            skill = self.skills.get(name)
            if skill is None:
                skill = Skill(name=name, trigger_pattern=trigger, steps=steps,
                              created_at=time.time())
                self.skills[name] = skill
            skill.success_count += 1
            self._save()

    def record_failure(self, name: str) -> None:
        with _lock:
            if name in self.skills:
                self.skills[name].failure_count += 1
                self._save()

    def best_for(self, problem: str, top_n: int = 3) -> list[Skill]:
        words = {w for w in problem.lower().split() if len(w) > 2}
        scored = []
        for skill in self.skills.values():
            overlap = len(words & set(skill.trigger_pattern.lower().split()))
            if overlap:
                scored.append((overlap * (skill.success_count + 1), skill))
        return [skill for _score, skill in sorted(scored, key=lambda x: x[0], reverse=True)[:top_n]]

    def to_prompt(self) -> str:
        if not self.skills:
            return "(no learned skills yet)"
        return "\n".join(
            f"- {s.name} (worked {s.success_count}x): {s.trigger_pattern}"
            for s in sorted(self.skills.values(), key=lambda x: -x.success_count)[:6]
        )

    def to_dict(self) -> list[dict]:
        return [
            {"name": s.name, "trigger": s.trigger_pattern,
             "success": s.success_count, "failure": s.failure_count, "steps": len(s.steps)}
            for s in sorted(self.skills.values(), key=lambda x: -x.success_count)
        ]

skill_library = SkillLibrary()
