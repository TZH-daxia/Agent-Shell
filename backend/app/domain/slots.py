"""槽位（slot）相关的纯逻辑：判空、取值清洗、必填校验、合并、会话状态快照。"""

from __future__ import annotations

import re
from typing import Any

EMPTY_WORDS = {"", "无", "没有", "不知道", "null", "none", "none.", "n/a"}


def present(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def label(field: dict[str, Any]) -> str:
    return (field.get("label") or field.get("name") or "").strip()


def question(field: dict[str, Any]) -> str:
    q = (field.get("question") or "").strip()
    if q:
        return q
    return f"请提供{field.get('label') or field.get('name')}。"


def missing_fields(task: dict[str, Any], slots: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        f
        for f in task.get("fields") or []
        if f.get("required") and not present((slots or {}).get(f.get("name")))
    ]


def coerce(field: dict[str, Any], raw: Any) -> Any:
    """Normalize a raw value to the field's type; returns None when unusable."""
    if raw is None:
        return None
    text = str(raw).strip().strip("\"'“”‘’。.，,")
    if text.lower() in EMPTY_WORDS:
        return None
    if field.get("type") == "number":
        m = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
        if not m:
            return None
        num = m.group(0)
        return float(num) if "." in num else int(num)
    return text[:120]


def merge_slots(task: dict[str, Any], current: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge newly extracted values into the collected slots, keeping only defined fields."""
    valid = {f["name"] for f in task.get("fields") or []}
    out = {k: v for k, v in (current or {}).items() if k in valid and present(v)}
    for f in task.get("fields") or []:
        name = f["name"]
        if name in incoming:
            value = coerce(f, incoming.get(name))
            if value is not None:
                out[name] = value
    return out


def state_payload(sess: dict[str, Any], tasks_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Build the `state` SSE event payload from the current session."""
    task = tasks_by_id.get(sess.get("task_id") or "")
    parked: list[dict[str, Any]] = []
    for tid, item in (sess.get("parked") or {}).items():
        p_task = tasks_by_id.get(tid)
        p_slots = item.get("slots") or {}
        if not p_task:
            continue
        parked.append(
            {
                "task_id": tid,
                "name": item.get("name") or p_task["name"],
                "slots": p_slots,
                "missing": [
                    {"name": f["name"], "label": label(f)} for f in missing_fields(p_task, p_slots)
                ],
            }
        )
    return {
        "phase": sess.get("phase", "idle"),
        "task": {"id": task["id"], "name": task["name"], "description": task.get("description", "")} if task else None,
        "slots": sess.get("slots") or {},
        "missing": (
            [
                {"name": f["name"], "label": label(f), "question": question(f)}
                for f in missing_fields(task, sess.get("slots") or {})
            ]
            if task
            else []
        ),
        "parked": parked,
    }
