"""任务接口执行器：Mock 返回占位符替换，或按配置发起真实 HTTP 请求。

参数位置按请求方式自动分配：
  - URL 中出现 {字段标识}          -> path（替换进路径）
  - POST / PUT / PATCH             -> body（JSON 或表单，由 content_type 决定）
  - GET / DELETE 及其它            -> query（拼接到 URL 后）
"""

from __future__ import annotations

import copy
import json
from typing import Any
from urllib.parse import quote

import httpx

from app.config import settings

BODY_METHODS = {"POST", "PUT", "PATCH"}


def pretty(data: Any) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception:
        return str(data)


def _substitute(value: Any, slots: dict[str, Any]) -> Any:
    if isinstance(value, str):
        for k, v in slots.items():
            value = value.replace("{{" + k + "}}", "" if v is None else str(v))
        return value
    if isinstance(value, list):
        return [_substitute(v, slots) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, slots) for k, v in value.items()}
    return value


def _fill_url(url: str, slots: dict[str, Any]) -> str:
    for k, v in slots.items():
        url = url.replace("{" + k + "}", quote(str(v), safe=""))
    return url


def split_params(task: dict[str, Any], slots: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Split collected slots into (path, query, body) parameters."""
    url_pattern = task.get("url") or ""
    method = (task.get("method") or "GET").upper()
    path_vals: dict[str, Any] = {}
    query: dict[str, Any] = {}
    body: dict[str, Any] = {}
    for f in task.get("fields") or []:
        name = f.get("name")
        if name not in slots:
            continue
        value = slots[name]
        loc = (f.get("location") or "auto").lower()
        if loc == "auto":
            if "{" + name + "}" in url_pattern:
                loc = "path"
            else:
                loc = "body" if method in BODY_METHODS else "query"
        if loc == "path":
            path_vals[name] = value
        elif loc == "query":
            query[name] = value
        elif loc == "body":
            # requests without body support fall back to the query string
            if method in BODY_METHODS:
                body[name] = value
            else:
                query[name] = value
    return path_vals, query, body


async def execute(task: dict[str, Any], slots: dict[str, Any]) -> dict[str, Any]:
    """Call the task endpoint (or return its mock response)."""
    if task.get("mock", True) or not (task.get("url") or "").strip():
        data = _substitute(copy.deepcopy(task.get("mock_response", {})), slots)
        return {"ok": True, "status": 200, "data": data, "error": None}

    method = (task.get("method") or "GET").upper()
    path_vals, query, body = split_params(task, slots)
    url = _fill_url((task.get("url") or "").strip(), path_vals)
    headers = {str(k): str(v) for k, v in (task.get("headers") or {}).items()}
    content_type = (task.get("content_type") or "json").lower()
    try:
        async with httpx.AsyncClient(timeout=settings.task_timeout_seconds) as client:
            if method in BODY_METHODS:
                if content_type == "form":
                    resp = await client.request(method, url, headers=headers, params=query or None, data=body)
                else:
                    resp = await client.request(method, url, headers=headers, params=query or None, json=body)
            else:
                resp = await client.request(method, url, headers=headers, params=query or None)
        status = resp.status_code
        try:
            data: Any = resp.json()
        except Exception:
            data = resp.text[:4000]
        if status >= 400:
            return {"ok": False, "status": status, "data": data, "error": f"接口返回 HTTP {status}"}
        return {"ok": True, "status": status, "data": data, "error": None}
    except Exception as exc:  # network / timeout / bad url
        return {"ok": False, "status": None, "data": None, "error": f"请求失败：{type(exc).__name__}: {exc}"}
