"""任务接口工作台：任务定义的增删改查与测试调用。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.schemas import Task, TestRequest
from app.domain.slots import coerce, label, missing_fields
from app.repositories import task_repo
from app.services import task_runner

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


def _validate_task(task: dict[str, Any]) -> None:
    names = [f["name"] for f in task.get("fields") or []]
    if len(names) != len(set(names)):
        raise HTTPException(status_code=400, detail="字段标识不能重复")

    if not task.get("mock", True):
        url = (task.get("url") or "").strip()
        if not url:
            raise HTTPException(status_code=400, detail="真实接口需要填写接口地址（http:// 或 https://）")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise HTTPException(status_code=400, detail="接口地址必须以 http:// 或 https:// 开头")
        for f in task.get("fields") or []:
            if (f.get("location") or "auto") == "path" and "{" + f["name"] + "}" not in url:
                raise HTTPException(
                    status_code=400,
                    detail=f"字段「{f.get('label') or f['name']}」设为路径参数，接口地址中需包含 {{{f['name']}}} 占位符",
                )


@router.get("")
async def list_tasks() -> list[dict[str, Any]]:
    return task_repo.load_tasks()


@router.post("")
async def create_task(payload: Task) -> dict[str, Any]:
    tasks = task_repo.load_tasks()
    task = payload.model_dump()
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
            task = payload.model_dump()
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
    result = await task_runner.execute(task, slots)
    return {"slots": slots, **result}
