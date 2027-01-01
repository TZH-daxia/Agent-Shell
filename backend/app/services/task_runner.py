"""任务接口执行器：按步骤顺序执行任务流水线（request 单次请求 / poll 轮询等待）。

占位符（接口地址、params、请求头、Mock 返回数据均支持）：
  - {{字段标识}}                          使用用户提供的字段值
  - {{steps.<key>.response.<点路径>}}     引用前面步骤的返回数据（路径支持 a.b.0.c）

参数位置按请求方式自动分配：
  - URL 中出现 {字段标识}          -> path（替换进路径）
  - POST / PUT / PATCH             -> body（JSON 或表单，由 content_type 决定）
  - GET / DELETE 及其它            -> query（拼接到 URL 后）

步骤的 params 中声明的额外参数（如引用上一步返回值）按同样规则分配位置。
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import time
from typing import Any, AsyncGenerator
from urllib.parse import quote

import httpx

from app.config import settings

BODY_METHODS = {"POST", "PUT", "PATCH"}

_REF_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_STEP_REF_RE = re.compile(r"^steps\.([A-Za-z0-9_]+)\.response(?:\.(.+))?$")

_MISSING = object()


def pretty(data: Any) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception:
        return str(data)


# --------------------------------------------------------------------------- #
# JSON 路径 / 占位符解析
# --------------------------------------------------------------------------- #


def dig(data: Any, path: str | None) -> Any:
    """Resolve a dotted path inside JSON-like data; returns _MISSING when absent."""
    if not path:
        return data
    cur = data
    for raw in str(path).split("."):
        seg = raw.strip()
        if not seg:
            continue
        if seg.startswith("[") and seg.endswith("]"):
            seg = seg[1:-1]
        if isinstance(cur, dict):
            if seg not in cur:
                return _MISSING
            cur = cur[seg]
        elif isinstance(cur, list):
            try:
                idx = int(seg)
            except ValueError:
                return _MISSING
            if idx < 0 or idx >= len(cur):
                return _MISSING
            cur = cur[idx]
        else:
            return _MISSING
    return cur


def _to_text(value: Any) -> str:
    if value is None or value is _MISSING:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _resolve_expr(expr: str, slots: dict[str, Any], step_results: dict[str, dict[str, Any]]) -> Any:
    expr = expr.strip()
    m = _STEP_REF_RE.match(expr)
    if m:
        key, path = m.group(1), m.group(2) or ""
        res = step_results.get(key)
        if not res:
            return _MISSING
        return dig(res.get("data"), path)
    if expr in slots:
        return slots[expr]
    return _MISSING


def substitute(value: Any, slots: dict[str, Any], step_results: dict[str, dict[str, Any]] | None = None) -> Any:
    """Recursively replace {{...}} placeholders with text (legacy behavior for mock data)."""
    step_results = step_results or {}
    if isinstance(value, str):
        if "{{" not in value:
            return value
        return _REF_RE.sub(
            lambda m: _to_text(_resolve_expr(m.group(1), slots, step_results)),
            value,
        )
    if isinstance(value, list):
        return [substitute(v, slots, step_results) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, slots, step_results) for k, v in value.items()}
    return value


def resolve_keep_type(value: Any, slots: dict[str, Any], step_results: dict[str, dict[str, Any]]) -> Any:
    """Replace placeholders in params while keeping the original JSON type for full-string refs."""
    if isinstance(value, str):
        stripped = value.strip()
        m = _REF_RE.fullmatch(stripped)
        if m:
            resolved = _resolve_expr(m.group(1), slots, step_results)
            return None if resolved is _MISSING else resolved
        return substitute(value, slots, step_results)
    if isinstance(value, list):
        return [resolve_keep_type(v, slots, step_results) for v in value]
    if isinstance(value, dict):
        return {k: resolve_keep_type(v, slots, step_results) for k, v in value.items()}
    return value


# --------------------------------------------------------------------------- #
# 条件判断（轮询直到 / 失败条件）
# --------------------------------------------------------------------------- #


def _loose_eq(a: Any, b: Any) -> bool:
    if a == b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() == str(b).lower()
    return str(a) == str(b)


def condition_met(cond: dict[str, Any] | None, data: Any) -> bool:
    if not cond:
        return False
    path = (cond.get("path") or "").strip()
    op = (cond.get("op") or "eq").lower()
    expected = cond.get("value")
    cur = dig(data, path) if path else data
    if op == "exists":
        return cur is not _MISSING and cur not in (None, "")
    if cur is _MISSING:
        return False
    if op == "eq":
        return _loose_eq(cur, expected)
    if op == "neq":
        return not _loose_eq(cur, expected)
    if op == "in":
        options = expected if isinstance(expected, list) else [expected]
        return any(_loose_eq(cur, o) for o in options)
    if op == "contains":
        if isinstance(cur, list):
            return any(_loose_eq(x, expected) for x in cur)
        return str(expected) in str(cur)
    return False


# --------------------------------------------------------------------------- #
# HTTP 参数分配与单次调用
# --------------------------------------------------------------------------- #


def _fill_url(url: str, path_vals: dict[str, Any]) -> str:
    for k, v in path_vals.items():
        url = url.replace("{" + k + "}", quote(_to_text(v), safe=""))
    return url


def split_params(
    task: dict[str, Any],
    step: dict[str, Any],
    slots: dict[str, Any],
    step_results: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Split collected slots + step params into (path, query, body) parameters."""
    step_results = step_results or {}
    url_pattern = step.get("url") or ""
    method = (step.get("method") or "GET").upper()
    allowed = set(step.get("fields") or [])
    path_vals: dict[str, Any] = {}
    query: dict[str, Any] = {}
    body: dict[str, Any] = {}

    def place(name: str, value: Any) -> None:
        if "{" + name + "}" in url_pattern:
            path_vals[name] = value
        elif method in BODY_METHODS:
            body[name] = value
        else:
            query[name] = value

    for f in task.get("fields") or []:
        name = f.get("name")
        if not name or (allowed and name not in allowed):
            continue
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
            if method in BODY_METHODS:
                body[name] = value
            else:
                query[name] = value

    for name, raw in (step.get("params") or {}).items():
        value = resolve_keep_type(raw, slots, step_results)
        if value is None:
            continue
        place(str(name), value)

    return path_vals, query, body


async def _call_step(
    task: dict[str, Any],
    step: dict[str, Any],
    slots: dict[str, Any],
    step_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Call one step endpoint (or return its mock response)."""
    if step.get("mock", True) or not (step.get("url") or "").strip():
        data = substitute(copy.deepcopy(step.get("mock_response", {})), slots, step_results)
        return {"ok": True, "status": 200, "data": data, "error": None, "mock": True}

    method = (step.get("method") or "GET").upper()
    path_vals, query, body = split_params(task, step, slots, step_results)
    raw_url = substitute((step.get("url") or "").strip(), slots, step_results)
    url = _fill_url(raw_url, path_vals)
    headers = {str(k): _to_text(substitute(str(v), slots, step_results)) for k, v in (step.get("headers") or {}).items()}
    content_type = (step.get("content_type") or "json").lower()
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
            return {"ok": False, "status": status, "data": data, "error": f"接口返回 HTTP {status}", "mock": False}
        return {"ok": True, "status": status, "data": data, "error": None, "mock": False}
    except Exception as exc:  # network / timeout / bad url
        return {
            "ok": False,
            "status": None,
            "data": None,
            "error": f"请求失败：{type(exc).__name__}: {exc}",
            "mock": False,
        }


# --------------------------------------------------------------------------- #
# 流水线执行
# --------------------------------------------------------------------------- #


async def run_pipeline(
    task: dict[str, Any], slots: dict[str, Any]
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Execute task steps in order, yielding ("step", payload) progress events and one final ("result", payload)."""
    steps = task.get("steps") or []
    results: dict[str, dict[str, Any]] = {}
    step_outputs: list[dict[str, Any]] = []
    overall_ok = True
    failed_key: str | None = None
    failed_error: str | None = None

    for index, step in enumerate(steps):
        key = str(step.get("key") or f"step{index + 1}")
        name = str(step.get("name") or key)
        stype = (step.get("type") or "request").lower()
        total = len(steps)
        yield (
            "step",
            {
                "stage": "executing",
                "step_key": key,
                "status": "running",
                "label": f"正在执行步骤 {index + 1}/{total}：「{name}」…",
            },
        )

        ok = False
        data: Any = None
        status: int | None = None
        error: str | None = None
        attempts = 1
        last_progress: Any = None
        mocked = True

        if stype == "poll":
            interval = max(0.05, int(step.get("interval_ms") or 2000) / 1000)
            timeout = max(1, int(step.get("timeout_s") or 120))
            deadline = time.monotonic() + timeout
            until = step.get("until") or None
            fail_when = step.get("fail_when") or None
            progress_path = (step.get("progress_path") or "").strip()
            attempts = 0
            while True:
                attempts += 1
                res = await _call_step(task, step, slots, results)
                status = res.get("status")
                mocked = bool(res.get("mock", False))
                if not res.get("ok"):
                    ok = False
                    error = res.get("error")
                    data = res.get("data")
                    break
                data = res.get("data")
                if progress_path:
                    p = dig(data, progress_path)
                    if p is not _MISSING and not isinstance(p, (dict, list)):
                        last_progress = p
                if fail_when and condition_met(fail_when, data):
                    ok = False
                    got = dig(data, fail_when.get("path") or "")
                    got_text = "" if got is _MISSING else _to_text(got)
                    error = f"轮询返回失败状态（{fail_when.get('path')} = {got_text}）"
                    break
                if until is None or condition_met(until, data):
                    ok = True
                    break
                if time.monotonic() >= deadline:
                    ok = False
                    error = f"轮询超时（{timeout} 秒内未满足完成条件）"
                    break
                hint = f"，当前进度 {last_progress}" if last_progress is not None else ""
                yield (
                    "step",
                    {
                        "stage": "executing",
                        "step_key": key,
                        "status": "running",
                        "label": f"正在等待「{name}」完成（第 {attempts} 次轮询{hint}）…",
                        "progress": last_progress,
                    },
                )
                await asyncio.sleep(interval)
        else:
            res = await _call_step(task, step, slots, results)
            ok = bool(res.get("ok"))
            data = res.get("data")
            status = res.get("status")
            error = res.get("error")
            mocked = bool(res.get("mock", False))

        step_out: dict[str, Any] = {
            "key": key,
            "name": name,
            "type": stype,
            "ok": ok,
            "status": status,
            "mock": mocked,
            "data": data,
            "error": error,
            "attempts": attempts,
        }
        if stype == "poll" and last_progress is not None:
            step_out["progress"] = last_progress
        step_outputs.append(step_out)
        results[key] = {"ok": ok, "data": data, "status": status, "error": error}

        yield (
            "step",
            {
                "stage": "executing",
                "step_key": key,
                "status": "done" if ok else "error",
                "label": (
                    f"步骤完成：{name}"
                    + (f"（轮询 {attempts} 次）" if stype == "poll" and ok else "")
                    if ok
                    else f"步骤失败：{name}（{error or '未知错误'}）"
                ),
            },
        )

        if not ok:
            overall_ok = False
            failed_key = key
            failed_error = error or "接口调用失败"
            break

    last = step_outputs[-1] if step_outputs else None
    yield (
        "result",
        {
            "ok": overall_ok,
            "task_id": task.get("id") or "",
            "task_name": task.get("name") or "",
            "slots": slots,
            "response": last.get("data") if last else None,
            "error": failed_error,
            "status": last.get("status") if last else None,
            "mock": all(bool(s.get("mock")) for s in step_outputs) if step_outputs else bool(task.get("mock", True)),
            "steps": step_outputs,
            "failed_step": failed_key,
        },
    )
