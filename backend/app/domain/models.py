"""领域模型：任务定义（支持多步骤接口流水线）与字段定义（同时也是 API 请求体的校验模型）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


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


class StepCondition(BaseModel):
    """步骤条件：对某一步响应的 JSON 数据按点路径取值后判断。"""

    path: str = ""
    op: Literal["eq", "neq", "in", "contains", "exists"] = "eq"
    value: Any = None

    @field_validator("path", mode="before")
    @classmethod
    def _clean_path(cls, v: str | None) -> str:
        return (v or "").strip()


class TaskStep(BaseModel):
    """任务流水线中的一个步骤：单次请求（request）或轮询等待（poll）。"""

    key: str
    name: str = ""
    type: Literal["request", "poll"] = "request"
    mock: bool = True
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    content_type: Literal["json", "form"] = "json"
    mock_response: Any = Field(default_factory=dict)
    # 该步骤使用的任务级字段标识；留空表示使用任务的全部字段
    fields: list[str] = Field(default_factory=list)
    # 额外参数（可包含 {{字段}} 或 {{steps.<key>.response.<path>}} 引用），按请求方式自动分配位置
    params: dict[str, Any] = Field(default_factory=dict)
    # 轮询配置（仅 type=poll 使用）
    interval_ms: int = 2000
    timeout_s: int = 120
    progress_path: str = ""
    until: StepCondition | None = None
    fail_when: StepCondition | None = None

    @field_validator("key")
    @classmethod
    def _clean_key(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("步骤标识不能为空")
        return v

    @field_validator("name", "url", "progress_path", mode="before")
    @classmethod
    def _clean_text(cls, v: str | None) -> str:
        return (v or "").strip()

    @field_validator("fields", mode="before")
    @classmethod
    def _clean_fields(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            text = v
            for sep in ("，", ",", "、", ";", "；", "\n"):
                text = text.replace(sep, "|")
            return [x.strip() for x in text.split("|") if x.strip()]
        return [str(x).strip() for x in v if str(x).strip()]

    @field_validator("params", mode="before")
    @classmethod
    def _clean_params(cls, v: Any) -> dict[str, Any]:
        if not v:
            return {}
        if isinstance(v, dict):
            return {str(k): val for k, val in v.items() if str(k).strip()}
        raise ValueError("params 必须是键值对象")

    @field_validator("headers", mode="before")
    @classmethod
    def _clean_headers(cls, v: Any) -> dict[str, str]:
        if not v:
            return {}
        return {str(k): str(val) for k, val in dict(v).items() if str(k).strip()}

    @field_validator("interval_ms")
    @classmethod
    def _clamp_interval(cls, v: int) -> int:
        return max(50, min(600000, int(v or 0) or 2000))

    @field_validator("timeout_s")
    @classmethod
    def _clamp_timeout(cls, v: int) -> int:
        return max(1, min(600, int(v or 0) or 120))


class Task(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    steps: list[TaskStep] = Field(default_factory=list)
    fields: list[TaskField] = Field(default_factory=list)
    enabled: bool = True
    # 兼容旧单接口定义的字段：steps 为空时会由这些字段生成单步；否则会被 steps[0] 覆盖
    mock: bool = True
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    content_type: Literal["json", "form"] = "json"
    mock_response: Any = Field(default_factory=dict)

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

    @model_validator(mode="after")
    def _ensure_steps(self) -> "Task":
        if not self.steps:
            self.steps = [legacy_step_from_dict(self.model_dump())]
        return self


def legacy_step_from_dict(data: dict[str, Any]) -> TaskStep:
    """把旧版单接口任务定义转换为一个单步骤。"""
    return TaskStep(
        key="main",
        name=(data.get("name") or "默认步骤").strip() or "默认步骤",
        type="request",
        mock=bool(data.get("mock", True)),
        method=data.get("method") or "GET",
        url=data.get("url") or "",
        headers=data.get("headers") or {},
        content_type=data.get("content_type") or "json",
        mock_response=data.get("mock_response") if data.get("mock_response") is not None else {},
    )


def normalize_task(data: dict[str, Any]) -> dict[str, Any]:
    """规范化任务字典：补全 steps（旧数据自动转成单步），并把旧版顶层字段镜像到第一步。"""
    task = dict(data)
    raw_steps = task.get("steps")
    steps: list[dict[str, Any]] = []
    if isinstance(raw_steps, list) and raw_steps:
        for i, raw in enumerate(raw_steps):
            if not isinstance(raw, dict):
                continue
            step = dict(raw)
            step.setdefault("key", f"step{i + 1}")
            step.setdefault("name", "")
            step.setdefault("type", "request")
            step.setdefault("mock", True)
            step.setdefault("method", "GET")
            step.setdefault("url", "")
            step.setdefault("headers", {})
            step.setdefault("content_type", "json")
            step.setdefault("mock_response", {})
            step.setdefault("fields", [])
            step.setdefault("params", {})
            step.setdefault("interval_ms", 2000)
            step.setdefault("timeout_s", 120)
            step.setdefault("progress_path", "")
            step.setdefault("until", None)
            step.setdefault("fail_when", None)
            steps.append(step)
    if not steps:
        steps = [legacy_step_from_dict(task).model_dump()]
    task["steps"] = steps
    first = steps[0]
    task["mock"] = bool(first.get("mock", True))
    task["method"] = first.get("method") or "GET"
    task["url"] = first.get("url") or ""
    task["headers"] = first.get("headers") or {}
    task["content_type"] = first.get("content_type") or "json"
    task["mock_response"] = first.get("mock_response") or {}
    return task


def _split_keywords(text: str) -> list[str]:
    for sep in ("，", ",", "、", ";", "；", "\n"):
        text = text.replace(sep, "|")
    return text.split("|")
