"""API 请求/响应模型（任务模型复用 app.domain.models）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.domain.models import Task, TaskField

__all__ = ["Task", "TaskField", "ChatRequest", "TestRequest"]


class ChatRequest(BaseModel):
    session_id: str
    message: str = ""
    task_id: str | None = None


class TestRequest(BaseModel):
    slots: dict[str, Any] = Field(default_factory=dict)
