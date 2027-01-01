"""任务接口工作台：任务定义的增删改查与测试调用。"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.schemas import Task, TestRequest
from app.domain.models import normalize_task
from app.domain.slots import coerce, label, missing_fields
from app.repositories import task_repo
from app.services import task_runner

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

_STEP_REF_PATTERN = re.compile(r"\{\{\s*steps\.([A-Za-z0-9_]+)\.")
_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")


def _collect_step_refs(step: dict[str, Any]) -> set[str]:
    scopes = {
        "url": step.get("url") or "",
        "headers": step.get("headers") or {},
        "params": step.get("params") or {},
        "mock_response": step.get("mock_response") or {},
    }
    refs: set[str] = set()
    for value in scopes.values():
        try:
            dumped = json.dumps(value, ensure_ascii=False)
        except Exception:
            dumped = str(value)
        refs.update(_STEP_REF_PATTERN.findall(dumped))
    return refs


def _validate_task(task: dict[str, Any]) -> None:
    names = [f["name"] for f in task.get("fields") or []]
    if len(names) != len(set(names)):
        raise HTTPException(status_code=400, detail="字段标识不能重复")
    field_names = set(names)

    steps = task.get("steps") or []
    if not steps:
        raise HTTPException(status_code=400, detail="至少需要配置一个步骤接口")

    seen_keys: list[str] = []
    for index, step in enumerate(steps):
        key = (step.get("key") or "").strip()
        step_name = (step.get("name") or key or f"第 {index + 1} 步").strip()
        prefix = f"步骤「{step_name}」"
        if not key:
            raise HTTPException(status_code=400, detail=f"第 {index + 1} 个步骤缺少步骤标识（key）")
        if not _KEY_PATTERN.match(key):
            raise HTTPException(status_code=400, detail=f"{prefix}的步骤标识只能包含字母、数字、下划线")
        if key in seen_keys:
            raise HTTPException(status_code=400, detail=f"步骤标识「{key}」重复")
        for ref in sorted(_collect_step_refs(step)):
            if ref not in seen_keys:
                raise HTTPException(
                    status_code=400,
                    detail=f"{prefix}引用了步骤「{ref}」，但它不存在于排在前面的步骤中",
                )
        for fname in step.get("fields") or []:
            if fname not in field_names:
                raise HTTPException(status_code=400, detail=f"{prefix}使用了未定义的字段「{fname}」")
        seen_keys.append(key)

        stype = (step.get("type") or "request").lower()
        if stype == "poll" and not step.get("until"):
            raise HTTPException(status_code=400, detail=f"{prefix}是轮询步骤，需要配置完成条件（until）")

        if not step.get("mock", True):
            url = (step.get("url") or "").strip()
            if not url:
                raise HTTPException(status_code=400, detail=f"{prefix}是真实接口，需要填写接口地址（http:// 或 https://）")
            if not (url.startswith("http://") or url.startswith("https://")):
                raise HTTPException(status_code=400, detail=f"{prefix}的接口地址必须以 http:// 或 https:// 开头")
            allowed = set(step.get("fields") or [])
            for f in task.get("fields") or []:
                fname = f["name"]
                if allowed and fname not in allowed:
                    continue
                if (f.get("location") or "auto") == "path" and "{" + fname + "}" not in url:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{prefix}的字段「{f.get('label') or fname}」设为路径参数，接口地址中需包含 {{{fname}}} 占位符",
                    )


@router.get("")
async def list_tasks() -> list[dict[str, Any]]:
    return task_repo.load_tasks()


@router.post("")
async def create_task(payload: Task) -> dict[str, Any]:
    tasks = task_repo.load_tasks()
    task = normalize_task(payload.model_dump())
    task["id"] = task.get("id") or task_repo.new_task_id()
    if any(t.get("id") == task["id"] for t in tasks):
        raise HTTPException(status_code=409, detail="任务 ID 已存在")
    _validate_task(task)
    tasks.append(task)
    task_repo.save_tasks(tasks)
    return task


@router.put("/{task_id}")
async def update_task(task_id: str, payload: Task) -> dict[str, Any]:
    tasks = task_repo.load_tasks()
    for idx, t in enumerate(tasks):
        if t.get("id") == task_id:
            task = normalize_task(payload.model_dump())
            task["id"] = task_id
            _validate_task(task)
            tasks[idx] = task
            task_repo.save_tasks(tasks)
            return task
    raise HTTPException(status_code=404, detail="任务不存在")


@router.delete("/{task_id}")
async def delete_task(task_id: str) -> dict[str, Any]:
    tasks = task_repo.load_tasks()
    remain = [t for t in tasks if t.get("id") != task_id]
    if len(remain) == len(tasks):
        raise HTTPException(status_code=404, detail="任务不存在")
    task_repo.save_tasks(remain)
    return {"ok": True, "id": task_id}


@router.post("/{task_id}/test")
async def test_task(task_id: str, payload: TestRequest) -> dict[str, Any]:
    task = task_repo.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    fields = {f["name"]: f for f in task.get("fields") or []}
    slots: dict[str, Any] = {}
    for name, raw in (payload.slots or {}).items():
        if name in fields:
            value = coerce(fields[name], raw)
            if value is not None:
                slots[name] = value
    missing = [label(f) for f in missing_fields(task, slots)]
    if missing:
        raise HTTPException(status_code=400, detail="缺少必填信息：" + "、".join(missing))
    result: dict[str, Any] | None = None
    async for event, data in task_runner.run_pipeline(task, slots):
        if event == "result":
            result = data
    if result is None:
        raise HTTPException(status_code=500, detail="流水线没有产生结果")
    return {"slots": slots, **result}
