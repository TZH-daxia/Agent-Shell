"""Agent 编排：一轮用户输入 → 一系列 SSE 事件。

状态机（会话保存在 session_repo）：
  idle --(路由命中任务)--> collect --(必填字段齐全)--> 执行接口 --> 流式总结 --> idle
  collect --(用户取消)--> idle
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncGenerator

from app.config import settings
from app.core import llm
from app.core.logging import get_logger
from app.domain.slots import (
    label,
    merge_slots,
    missing_fields,
    state_payload,
)
from app.repositories import session_repo, task_repo
from app.services import prompts, rule_engine, task_runner

log = get_logger("agent")


def ev(event: str, data: Any) -> str:
    """Serialize one Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _text_tokens(text: str) -> AsyncGenerator[str, None]:
    """Emit a non-LLM text with a typewriter effect (template fallback replies)."""
    size = 2 if len(text) < 80 else 4
    for i in range(0, len(text), size):
        yield text[i : i + size]
        await asyncio.sleep(0.012)


def _history_text(sess: dict[str, Any], limit: int | None = None) -> str:
    """Compact recent history as plain text for the routing prompt."""
    limit = limit or max(2, settings.history_prompt_messages)
    hist = (sess.get("history") or [])[-limit:]
    lines = []
    for m in hist:
        role = "用户" if m.get("role") == "user" else "客服"
        content = str(m.get("content") or "")
        if len(content) > 200:
            content = content[:200] + "…"
        lines.append(f"{role}：{content}")
    return "\n".join(lines)


def _task_options(tasks: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{"id": t["id"], "name": t["name"], "description": t.get("description", "")} for t in tasks]


# --------------------------------------------------------------------------- #
# collect / execute stage
# --------------------------------------------------------------------------- #


async def _guide_or_execute(
    sess: dict[str, Any],
    task: dict[str, Any],
    tasks_by_id: dict[str, dict[str, Any]],
    *,
    fresh: bool,
    retry: bool = False,
) -> AsyncGenerator[str, None]:
    missing = missing_fields(task, sess["slots"])

    if missing:
        fallback = prompts.followup_fallback(task, missing, fresh=fresh, retry=retry)
        # the model writes the guidance / follow-up itself; the template above is only a fallback
        text = ""
        if llm.available():
            async for delta in llm.chat_stream(prompts.followup_messages(sess, task, fresh=fresh, retry=retry)):
                text += delta
                yield ev("token", {"text": delta})
        if not text.strip():
            log.info("[followup] task=%s llm unavailable/failed -> template fallback (fresh=%s retry=%s)", task["id"], fresh, retry)
            text = fallback
            async for chunk in _text_tokens(text):
                yield ev("token", {"text": chunk})
        sess["history"].append({"role": "assistant", "content": text})
        session_repo.trim_history(sess)
        yield ev("state", state_payload(sess, tasks_by_id))
        yield ev("done", {})
        return

    # ---- all required slots collected -> execute the task endpoint ---- #
    yield ev("step", {"stage": "executing", "status": "running", "label": f"正在调用「{task['name']}」接口…"})
    t0 = time.perf_counter()
    result = await task_runner.execute(task, sess["slots"])
    log.info(
        "[task_call] task=%s(%s) mock=%s ok=%s status=%s duration=%.0fms slots=%s",
        task["name"],
        task["id"],
        bool(task.get("mock", True)),
        result.get("ok"),
        result.get("status"),
        (time.perf_counter() - t0) * 1000,
        json.dumps(sess["slots"], ensure_ascii=False),
    )
    yield ev(
        "result",
        {
            "ok": bool(result.get("ok")),
            "task_id": task["id"],
            "task_name": task["name"],
            "slots": sess["slots"],
            "response": result.get("data"),
            "error": result.get("error"),
            "status": result.get("status"),
            "mock": bool(task.get("mock", True)),
        },
    )
    yield ev(
        "step",
        {
            "stage": "executing",
            "status": "done" if result.get("ok") else "error",
            "label": "接口调用成功" if result.get("ok") else f"接口调用失败：{result.get('error')}",
        },
    )

    yield ev("step", {"stage": "composing", "status": "running", "label": "正在整理结果…"})
    full = ""
    if llm.available():
        async for delta in llm.chat_stream(prompts.compose_messages(task, sess["slots"], result)):
            full += delta
            yield ev("token", {"text": delta})
    if not full:
        full = prompts.fallback_answer(task, result)
        async for chunk in _text_tokens(full):
            yield ev("token", {"text": chunk})
    yield ev("step", {"stage": "composing", "status": "done", "label": "已完成"})

    sess["history"].append({"role": "assistant", "content": full})
    session_repo.trim_history(sess)
    sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
    yield ev("state", state_payload(sess, tasks_by_id))
    yield ev("done", {})


# --------------------------------------------------------------------------- #
# chit-chat / general Q&A stage (optional web search)
# --------------------------------------------------------------------------- #


async def _chat_turn(
    session_id: str,
    sess: dict[str, Any],
    tasks: list[dict[str, Any]],
    tasks_by_id: dict[str, dict[str, Any]],
    text: str,
) -> AsyncGenerator[str, None]:
    """Non-task message: decide whether to search the web, then stream a model reply."""
    search_results: list[dict[str, Any]] = []

    if llm.search_available():
        yield ev("step", {"stage": "search_decide", "status": "running", "label": "正在判断是否需要联网搜索…"})
        system, user = prompts.chat_search_decision_messages(sess, text)
        decide = await llm.chat_json(system, user)
        if decide is not None:
            need = bool(decide.get("search"))
            query = str(decide.get("query") or "").strip()
        else:
            need = rule_engine.needs_search(text)
            query = text.strip()[:80]
        if need and not query:
            query = text.strip()[:80]

        if need and query:
            yield ev("step", {"stage": "search_decide", "status": "done", "label": f"需要联网搜索：{query}"})
            yield ev("step", {"stage": "searching", "status": "running", "label": f"正在联网搜索「{query}」…"})
            t0 = time.perf_counter()
            try:
                search_results = await llm.web_search(query, ori_question=text, count=settings.search_top_k)
                log.info(
                    "[search] session=%s query=%r results=%d duration=%.0fms",
                    session_id,
                    query,
                    len(search_results),
                    (time.perf_counter() - t0) * 1000,
                )
                yield ev("step", {"stage": "searching", "status": "done", "label": f"搜索到 {len(search_results)} 条结果"})
            except RuntimeError as exc:
                search_results = []
                log.warning("[search] query=%r failed: %s", query, exc)
                yield ev("step", {"stage": "searching", "status": "error", "label": f"联网搜索失败：{exc}"})
            else:
                if search_results:
                    yield ev(
                        "sources",
                        [
                            {
                                "title": r.get("title") or r.get("url") or "",
                                "url": r.get("url") or "",
                                "site_name": r.get("site_name"),
                                "date": r.get("date"),
                            }
                            for r in search_results
                        ],
                    )
        else:
            yield ev("step", {"stage": "search_decide", "status": "done", "label": "无需联网搜索"})

    yield ev("step", {"stage": "chatting", "status": "running", "label": "正在思考回复…"})
    full = ""
    if llm.available():
        async for delta in llm.chat_stream(prompts.chat_messages(sess, text, tasks, search_results)):
            full += delta
            yield ev("token", {"text": delta})
    if not full.strip():
        full = prompts.chat_fallback_reply(text, tasks)
        async for chunk in _text_tokens(full):
            yield ev("token", {"text": chunk})
    yield ev("step", {"stage": "chatting", "status": "done", "label": "已完成"})

    sess["history"].append({"role": "user", "content": text})
    sess["history"].append({"role": "assistant", "content": full})
    session_repo.trim_history(sess)
    yield ev("state", state_payload(sess, tasks_by_id))
    yield ev("done", {})


# --------------------------------------------------------------------------- #
# main entry: one user turn -> SSE events
# --------------------------------------------------------------------------- #


async def run(session_id: str, message: str = "", task_id_hint: str | None = None) -> AsyncGenerator[str, None]:
    sess = session_repo.get_session(session_id)
    text = (message or "").strip()
    tasks = task_repo.list_enabled_tasks()
    tasks_by_id = {t["id"]: t for t in tasks}

    # 0) quick-pick: frontend clicked a task option
    if task_id_hint:
        task = tasks_by_id.get(task_id_hint)
        if not task:
            yield ev("error", {"message": "该任务不存在或已停用，请刷新任务列表后重试。"})
            yield ev("done", {})
            return
        sess.update({"task_id": task["id"], "slots": {}, "phase": "collect", "fail_count": 0})
        sess["history"].append({"role": "user", "content": f"我要办理：{task['name']}"})
        yield ev("step", {"stage": "routing", "status": "done", "label": f"已选择任务「{task['name']}」"})
        yield ev("state", state_payload(sess, tasks_by_id))
        async for e in _guide_or_execute(sess, task, tasks_by_id, fresh=True):
            yield e
        return

    if not text:
        yield ev("error", {"message": "消息不能为空"})
        yield ev("done", {})
        return

    # 1) cancel during an active task
    if sess.get("phase") == "collect" and rule_engine.is_cancel(text):
        task = tasks_by_id.get(sess.get("task_id") or "")
        name = task["name"] if task else "当前任务"
        sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
        log.info("[cancel] session=%s task=%s", session_id, name)
        reply = f"好的，已取消「{name}」。还有什么可以帮您？"
        sess["history"].append({"role": "user", "content": text})
        sess["history"].append({"role": "assistant", "content": reply})
        session_repo.trim_history(sess)
        yield ev("step", {"stage": "routing", "status": "done", "label": "已取消当前任务"})
        async for chunk in _text_tokens(reply):
            yield ev("token", {"text": chunk})
        yield ev("options", _task_options(tasks))
        yield ev("state", state_payload(sess, tasks_by_id))
        yield ev("done", {})
        return

    # 2) idle -> route to a task
    if sess.get("phase", "idle") != "collect":
        yield ev("step", {"stage": "routing", "status": "running", "label": "正在识别意图并匹配任务…"})
        decision: dict[str, Any] | None = None
        if llm.available():
            history = _history_text(sess)
            user_content = (f"最近对话：\n{history}\n\n" if history else "") + f"用户输入：{text}"
            decision = await llm.chat_json(prompts.routing_system(tasks), user_content)

        routed: str | None = None
        route_slots: dict[str, Any] = {}
        if decision is not None:
            # the model answered: trust its decision, never override it with keyword rules
            if decision.get("action") == "task" and decision.get("task_id") in tasks_by_id:
                routed = decision["task_id"]
                if isinstance(decision.get("slots"), dict):
                    route_slots = decision["slots"]
        else:
            # LLM unavailable or the call failed -> rule-based fallback
            routed = rule_engine.rule_route(text, tasks)

        log.info(
            "[route] session=%s routed=%s source=%s text=%r",
            session_id,
            routed or ("chat" if decision is not None else None),
            "llm" if decision is not None else "rules",
            text[:80],
        )

        if routed is None:
            if decision is not None:
                # the model decided this is not a task -> chit-chat / general Q&A (with optional web search)
                yield ev("step", {"stage": "routing", "status": "done", "label": "判断为闲聊 / 通用问答"})
                async for e in _chat_turn(session_id, sess, tasks, tasks_by_id, text):
                    yield e
                return
            # LLM unavailable or failed -> rule fallback: guide the user to pick a task
            yield ev("step", {"stage": "routing", "status": "done", "label": "未匹配到明确任务，正在引导用户选择"})
            reply = ""
            if decision and isinstance(decision.get("reply"), str):
                reply = decision["reply"].strip()
            if not reply:
                reply = prompts.chat_fallback_reply(text, tasks)
            sess["history"].append({"role": "user", "content": text})
            sess["history"].append({"role": "assistant", "content": reply})
            session_repo.trim_history(sess)
            async for chunk in _text_tokens(reply):
                yield ev("token", {"text": chunk})
            yield ev("options", _task_options(tasks))
            yield ev("state", state_payload(sess, tasks_by_id))
            yield ev("done", {})
            return

        task = tasks_by_id[routed]
        sess.update({"task_id": task["id"], "slots": {}, "phase": "collect", "fail_count": 0})
        sess["history"].append({"role": "user", "content": text})
        if decision is None and not route_slots:
            route_slots = rule_engine.rule_extract(task, text, {})
        sess["slots"] = merge_slots(task, {}, route_slots)
        yield ev("step", {"stage": "routing", "status": "done", "label": f"已匹配任务「{task['name']}」"})
        yield ev("state", state_payload(sess, tasks_by_id))
        async for e in _guide_or_execute(sess, task, tasks_by_id, fresh=True):
            yield e
        return

    # 3) collecting slots for the current task
    task = tasks_by_id.get(sess.get("task_id") or "")
    if not task:
        sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
        reply = "当前任务已失效，请重新告诉我您想办理什么业务。"
        async for chunk in _text_tokens(reply):
            yield ev("token", {"text": chunk})
        yield ev("state", state_payload(sess, tasks_by_id))
        yield ev("done", {})
        return

    yield ev("step", {"stage": "extracting", "status": "running", "label": f"正在提取「{task['name']}」所需信息…"})
    extracted: dict[str, Any] | None = None
    if llm.available():
        data = await llm.chat_json(prompts.extract_system(task, sess["slots"]), f"用户输入：{text}")
        if data is not None and isinstance(data.get("slots"), dict):
            extracted = data["slots"]
    if extracted is None:
        # LLM unavailable or the call failed -> rule-based fallback
        extracted = rule_engine.rule_extract(task, text, sess["slots"], assume_answer=True)

    before = dict(sess["slots"])
    sess["slots"] = merge_slots(task, sess["slots"], extracted)
    new_slots = {k: v for k, v in sess["slots"].items() if before.get(k) != v}
    log.info(
        "[extract] session=%s task=%s source=%s new_slots=%s",
        session_id,
        task["id"],
        "llm" if llm.available() else "rules",
        json.dumps(new_slots, ensure_ascii=False),
    )
    if new_slots:
        got = "、".join(f"{k}={v}" for k, v in new_slots.items())
        yield ev("step", {"stage": "extracting", "status": "done", "label": f"已提取：{got}"})
    else:
        yield ev("step", {"stage": "extracting", "status": "done", "label": "本轮未提取到新信息"})

    sess["history"].append({"role": "user", "content": text})
    yield ev("state", state_payload(sess, tasks_by_id))
    async for e in _guide_or_execute(sess, task, tasks_by_id, fresh=False, retry=not new_slots):
        yield e
