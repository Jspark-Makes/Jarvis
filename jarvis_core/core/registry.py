"""The tool registry: one declaration per capability, one executor for all.

WHY A REGISTRY
    The brain, the agents, the automation engine and the UI must all see the SAME
    list of what JARVIS can do, with the same safety level, the same parameter
    shape and the same honest description. A registry makes that list a value
    rather than a convention spread over five `if` chains.

A DECLARATION IS A PROMISE
    `ToolSpec.description` is returned to the model as the tool's purpose, and
    shown verbatim in the Tools page. A tool that does not work must not be
    declared — the spec forbids placeholder buttons presented as complete.
    `available()` lets a tool say "needs psutil" / "Windows only" and the UI
    renders it as unavailable with the reason, instead of failing on click.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from jarvis_core.safety import ActionLevel, Guard, GuardFailure, guard as default_guard

ToolFn = Callable[[dict[str, Any]], Any]
AvailabilityFn = Callable[[], tuple[bool, str]]


@dataclass
class ToolResult:
    """What a tool returns. `text` is what the user/model reads."""

    ok: bool
    tool: str
    text: str = ""
    data: Any = None
    error: str = ""
    level: ActionLevel = ActionLevel.SAFE
    ms: int = 0
    needs_approval: bool = False
    approval_token: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "tool": self.tool, "text": self.text,
                "data": self.data, "error": self.error,
                "level": int(self.level), "level_label": self.level.label,
                "ms": self.ms, "needs_approval": self.needs_approval,
                "approval_token": self.approval_token}


@dataclass
class ToolSpec:
    name: str
    action: str                         # key into the safety level table
    description: str
    fn: ToolFn
    params: dict[str, str] = field(default_factory=dict)
    category: str = "general"
    agent: str = ""                     # owning specialist agent, if any
    availability: Optional[AvailabilityFn] = None

    def available(self) -> tuple[bool, str]:
        if self.availability is None:
            return True, ""
        try:
            return self.availability()
        except Exception as exc:
            return False, f"availability check failed: {exc}"

    def to_dict(self, *, include_schema: bool = True) -> dict[str, Any]:
        ok, why = self.available()
        out = {"name": self.name, "action": self.action,
               "description": self.description, "category": self.category,
               "agent": self.agent, "available": ok,
               "unavailable_reason": why}
        if include_schema:
            out["params"] = dict(self.params)
        return out


class ToolRegistry:
    def __init__(self, guard: Optional[Guard] = None) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.guard = guard or default_guard()

    # ── declaration ───────────────────────────────────────────────────────
    def register(self, spec: ToolSpec) -> ToolSpec:
        if not spec.name or not callable(spec.fn):
            raise ValueError("a tool needs a name and a callable")
        self._tools[spec.name] = spec
        return spec

    def tool(self, *, name: str, action: str, description: str,
             params: Optional[dict[str, str]] = None, category: str = "general",
             agent: str = "", availability: Optional[AvailabilityFn] = None
             ) -> Callable[[ToolFn], ToolFn]:
        """Decorator form used by every module:

            @registry.tool(name="system_info", action="system_info", ...)
            def system_info(args): ...
        """
        def wrap(fn: ToolFn) -> ToolFn:
            self.register(ToolSpec(name=name, action=action, description=description,
                                   fn=fn, params=dict(params or {}),
                                   category=category, agent=agent,
                                   availability=availability))
            return fn
        return wrap

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    # ── lookup ────────────────────────────────────────────────────────────
    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(str(name))

    def names(self) -> list[str]:
        return sorted(self._tools)

    def specs(self, category: str = "") -> list[ToolSpec]:
        items = [t for t in self._tools.values() if not category or t.category == category]
        return sorted(items, key=lambda t: (t.category, t.name))

    def catalogue(self) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in self.specs()]

    def prompt_catalogue(self) -> str:
        """Tool list for the model's system prompt. Available tools only."""
        lines: list[str] = []
        for spec in self.specs():
            ok, _ = spec.available()
            if not ok:
                continue
            params = ", ".join(f"{k}" for k in spec.params) if spec.params else ""
            lines.append(f"- {spec.name}({params}): {spec.description}")
        return "\n".join(lines)

    # ── execution ─────────────────────────────────────────────────────────
    def execute(self, name: str, args: dict[str, Any] | None = None, *,
                token: str = "") -> ToolResult:
        """Run one tool through the safety gate and return an honest result.

        The token is supplied by the INTERFACE after it verified one. There is no
        `approved=True` parameter: a model-callable shortcut to "skip the gate"
        is exactly the hole this design exists to close.
        """
        spec = self.get(name)
        if spec is None:
            return ToolResult(False, str(name), error=f"unknown tool {name!r}")
        args = {k: v for k, v in dict(args or {}).items() if v is not None}

        ok, why = spec.available()
        if not ok:
            return ToolResult(False, name, error=f"{name} is unavailable: {why}")

        level = self.guard._level(spec.action)
        gate = self.guard.check(spec.action, args, token=token,
                                paths=list(args.get("paths") or []))
        if not gate.allowed:
            if gate.needs_approval:
                return ToolResult(False, name, level=level, needs_approval=True,
                                  error=gate.reason)
            return ToolResult(False, name, level=level, error=gate.reason)

        started = time.perf_counter()
        try:
            raw = spec.fn(args)
        except GuardFailure as exc:
            return ToolResult(False, name, level=level, error=str(exc),
                              ms=int((time.perf_counter() - started) * 1000))
        except Exception as exc:                     # a tool bug must not kill the app
            return ToolResult(False, name, level=level,
                              error=f"{type(exc).__name__}: {exc}",
                              ms=int((time.perf_counter() - started) * 1000))
        ms = int((time.perf_counter() - started) * 1000)

        if isinstance(raw, ToolResult):
            raw.level = raw.level or level
            raw.ms = raw.ms or ms
            return raw
        if isinstance(raw, dict) and {"ok", "text"} <= set(raw):
            return ToolResult(bool(raw.get("ok")), name, text=str(raw.get("text") or ""),
                              data=raw.get("data"), error=str(raw.get("error") or ""),
                              level=level, ms=ms)
        return ToolResult(True, name, text=str(raw or ""), data=raw, level=level, ms=ms)


def summarise(specs: Iterable[ToolSpec]) -> dict[str, int]:
    """Counts for the dashboard: total and available."""
    out: dict[str, int] = {"total": 0, "available": 0}
    for spec in specs:
        out["total"] += 1
        if spec.available()[0]:
            out["available"] += 1
    return out
