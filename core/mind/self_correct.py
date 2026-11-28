# PILLAR 5 - classify own failures and retry differently.
from __future__ import annotations
import json
from dataclasses import dataclass
from enum import Enum
from core.mind import journal
from core.mind import prompt as mind_prompt

class ErrorKind(str, Enum):
    TRANSIENT = "transient"
    PARAMETER = "parameter"
    WRONG_TOOL = "wrong_tool"
    MISSING_INFO = "missing_info"
    PERMISSION = "permission"
    UNKNOWN = "unknown"

SYSTEM = """Classify why a tool call failed. Return strict JSON:
{"kind": "transient|parameter|wrong_tool|missing_info|permission|unknown",
 "explanation": "brief",
 "fix": {"action": "retry_same|retry_fixed_params|different_tool|give_up",
         "params": {}, "tool": ""}}"""

@dataclass
class Correction:
    kind: ErrorKind
    explanation: str
    action: str
    params: dict
    tool: str | None

# Deterministic classification first — cheap, offline, and right most of the time.
_TRANSIENT_MARKERS = ("timeout", "timed out", "connection", "temporarily",
                       "rate limit", "busy", "unavailable", "reset by peer")

class SelfCorrector:
    def __init__(self, executor, max_retries: int = 2) -> None:
        self.executor = executor
        self.max_retries = max_retries

    def classify(self, action: dict, error: str) -> Correction:
        lowered = (error or "").lower()
        if any(marker in lowered for marker in _TRANSIENT_MARKERS):
            return Correction(ErrorKind.TRANSIENT, "Looks like a transient failure.",
                              "retry_same", {}, None)
        if "not permitted" in lowered or "forbidden" in lowered or "denied" in lowered:
            return Correction(ErrorKind.PERMISSION, "Blocked by policy.", "give_up", {}, None)
        if "no mind executor route" in lowered or "not found" in lowered:
            return Correction(ErrorKind.WRONG_TOOL, "The chosen tool is not available.",
                              "give_up", {}, None)

        data = mind_prompt.ask_json(SYSTEM, json.dumps({"action": action, "error": error}), timeout=45)
        fix = (data or {}).get("fix") or {}
        try:
            kind = ErrorKind((data or {}).get("kind", "unknown"))
        except ValueError:
            kind = ErrorKind.UNKNOWN
        return Correction(kind, str((data or {}).get("explanation", error))[:200],
                          str(fix.get("action", "give_up")), fix.get("params", {}) or {},
                          fix.get("tool"))

    def recover(self, action: dict, error: str, attempt: int = 0):
        if attempt >= self.max_retries:
            return None
        fix = self.classify(action, error)
        journal.record("reflect", f"Correction [{fix.kind.value}]: {fix.explanation}")
        if fix.action == "give_up":
            return None
        if fix.action == "retry_same":
            result = self.executor.run(action)
            return result.output if result.success else None
        if fix.action == "retry_fixed_params":
            merged = {"tool": action.get("tool"),
                      "params": {**(action.get("params") or {}), **(fix.params or {})}}
            result = self.executor.run(merged)
            return result.output if result.success else self.recover(merged, result.error, attempt + 1)
        if fix.action == "different_tool" and fix.tool:
            alternative = {"tool": fix.tool, "params": fix.params or {}}
            result = self.executor.run(alternative)
            return result.output if result.success else self.recover(alternative, result.error, attempt + 1)
        return None
