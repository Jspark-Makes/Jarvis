"""A UI-independent Core V1 service used by Qt, CLI and HTTP adapters."""

from __future__ import annotations

from typing import Any, Optional

from jarvis_core.core.brain import Brain, Turn
from jarvis_core.core.registry import ToolResult
from jarvis_core.memory.store import MemoryStore


class JarvisService:
    """One stable entry point for application adapters."""

    def __init__(self, *, store: Optional[MemoryStore] = None,
                 brain: Optional[Brain] = None, offline_only: bool = False) -> None:
        self.store = store or MemoryStore()
        self.brain = brain or Brain(store=self.store, offline_only=offline_only)

    def ask(self, text: str, *, session: str = "",
            images: tuple[str, ...] = (), allow_model: bool = True) -> Turn:
        return self.brain.ask(text, session=session, images=images,
                              allow_model=allow_model)

    def run_tool(self, name: str, args: Optional[dict[str, Any]] = None,
                 *, token: str = "") -> ToolResult:
        return self.brain.run_tool(name, args or {}, token=token)

    def capabilities(self) -> dict[str, Any]:
        return self.brain.capabilities()

    def history(self, session: str, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.history(session, limit=limit)

    def tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_tasks(limit=limit)

    def create_task(self, kind: str, title: str, *,
                    detail: str = "", status: str = "pending",
                    task_id: str = "") -> dict[str, Any]:
        tid = self.store.upsert_task(
            task_id or None, kind=kind, title=title,
            status=status, detail=detail,
        )
        task = self.store.get_task(tid)
        if task is None:
            raise RuntimeError("task creation did not persist")
        return task

    def update_task(self, task_id: str, *, status: str,
                    title: str = "", detail: str = "") -> dict[str, Any]:
        existing = self.store.get_task(task_id)
        if existing is None:
            raise KeyError(f"unknown task {task_id}")
        self.store.upsert_task(
            task_id, kind=str(existing["kind"]),
            title=title or str(existing["title"]),
            status=status, detail=detail,
        )
        return self.store.get_task(task_id) or {}
