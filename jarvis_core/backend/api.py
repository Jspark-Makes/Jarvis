"""Small FastAPI surface for the independent JARVIS core."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from jarvis_core.interface.service import JarvisService


class AskRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    session: str = ""
    allow_model: bool = True


class ToolRequest(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)
    token: str = ""


class TaskRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=300)
    detail: str = Field(default="", max_length=4000)
    status: str = "pending"


class TaskUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=40)
    title: str = Field(default="", max_length=300)
    detail: str = Field(default="", max_length=4000)


def create_app(service: Optional[JarvisService] = None) -> FastAPI:
    service = service or JarvisService()
    app = FastAPI(title="JARVIS Core", version="1.0.0", docs_url=None,
                  redoc_url=None)

    @app.get("/api/core/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "capabilities": service.capabilities()}

    @app.post("/api/core/ask")
    def ask(body: AskRequest) -> dict[str, Any]:
        return service.ask(body.text, session=body.session,
                           allow_model=body.allow_model).to_dict()

    @app.post("/api/core/tools/{name}")
    def run_tool(name: str, body: ToolRequest) -> dict[str, Any]:
        return service.run_tool(name, body.args, token=body.token).to_dict()

    @app.post("/api/core/tasks")
    def create_task(body: TaskRequest) -> dict[str, Any]:
        return service.create_task(body.kind, body.title,
                                   detail=body.detail, status=body.status)

    @app.get("/api/core/tasks")
    def list_tasks(limit: int = 50) -> dict[str, Any]:
        return {"tasks": service.tasks(limit=max(1, min(limit, 200)))}

    @app.get("/api/core/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        task = service.store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return task

    @app.patch("/api/core/tasks/{task_id}")
    def update_task(task_id: str, body: TaskUpdate) -> dict[str, Any]:
        try:
            return service.update_task(task_id, status=body.status,
                                       title=body.title, detail=body.detail)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return app
