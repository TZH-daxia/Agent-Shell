"""领域模型：任务接口定义与字段定义（同时也是 API 请求体的校验模型）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class TaskField(BaseModel):
    name: str
    label: str = ""
    type: Literal["string", "number"] = "string"
    required: bool = True
    question: str = ""
    example: str = ""
    # 参数位置：auto 时按请求方式自动分配（GET/DELETE -> query，POST/PUT/PATCH -> body，URL 含 {name} -> path）
    location: Literal["auto", "query", "path", "body"] = "auto"

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("字段标识不能为空")
        return v

    @field_validator("label", mode="before")
    @classmethod
    def _clean_label(cls, v: str | None) -> str:
        return (v or "").strip()

    @field_validator("question", mode="before")
    @classmethod
    def _clean_question(cls, v: str | None) -> str:
        return (v or "").strip()

    @field_validator("example", mode="before")
    @classmethod
    def _clean_example(cls, v: Any) -> str:
        return "" if v is None else str(v).strip()


class Task(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    mock: bool = True
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    # 请求体格式（POST / PUT / PATCH）：json = application/json，form = application/x-www-form-urlencoded
    content_type: Literal["json", "form"] = "json"
    mock_response: Any = Field(default_factory=dict)
    fields: list[TaskField] = Field(default_factory=list)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _clean_task_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("任务名称不能为空")
        return v

    @field_validator("description", mode="before")
    @classmethod
    def _clean_description(cls, v: str | None) -> str:
        return (v or "").strip()

    @field_validator("keywords", mode="before")
    @classmethod
    def _clean_keywords(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [k.strip() for k in _split_keywords(v) if k.strip()]
        return [str(k).strip() for k in v if str(k).strip()]

    @field_validator("headers", mode="before")
    @classmethod
    def _clean_headers(cls, v: Any) -> dict[str, str]:
        if not v:
            return {}
        return {str(k): str(val) for k, val in dict(v).items() if str(k).strip()}


def _split_keywords(text: str) -> list[str]:
    for sep in ("，", ",", "、", ";", "；", "\n"):
        text = text.replace(sep, "|")
    return text.split("|")
