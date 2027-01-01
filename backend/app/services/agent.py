"""Agent 编排：一轮用户输入 → 一系列 SSE 事件。

状态机（会话保存在 session_repo）：
  idle --(路由命中任务)--> collect --(必填字段齐全)--> 执行接口 --> 流式总结 --> idle
  collect 阶段由模型理解用户输入并决定：继续收集 / 结束任务(cancel) / 切换任务(switch) / 闲聊(chat)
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
# parked drafts: temporarily save a task's progress and resume it later
# --------------------------------------------------------------------------- #


def _parked_map(sess: dict[str, Any]) -> dict[str, Any]:
    parked = sess.get("parked")
    if not isinstance(parked, dict):
        parked = {}
        sess["parked"] = parked
    return parked


def _park_task(sess: dict[str, Any], task: dict[str, Any], slots: dict[str, Any]) -> bool:
    """Save the current progress of a task; returns True when something was saved."""
    parked = _parked_map(sess)
    saved = {
        k: v
        for k, v in (slots or {}).items()
        if v is not None and str(v).strip() != ""
    }
    if saved:
        parked[task["id"]] = {"name": task["name"], "slots": saved}
        return True
    parked.pop(task["id"], None)
    return False


def _take_parked(sess: dict[str, Any], task_id: str) -> dict[str, Any] | None:
    """Pop the parked draft of a task and return its slots (None when nothing was parked)."""
    item = _parked_map(sess).pop(task_id, None)
    return dict(item.get("slots") or {}) if item else None


def _parked_for_prompt(
    sess: dict[str, Any], tasks_by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tid, item in _parked_map(sess).items():
        task = tasks_by_id.get(tid)
        if not task:
            continue
        slots = item.get("slots") or {}
        fields = task.get("fields") or []
        collected = {
            label(f): slots[f["name"]]
            for f in fields
            if f.get("name") in slots and slots.get(f["name"]) not in (None, "")
        }
        out.append(
            {
                "task_id": tid,
                "name": task["name"],
                "collected": collected,
                "missing": [label(f) for f in missing_fields(task, slots)],
            }
        )
    return out


def _parked_brief(task: dict[str, Any], slots: dict[str, Any]) -> str:
    fields = task.get("fields") or []
    collected = [
        f"{label(f)}：{slots[f['name']]}"
        for f in fields
        if f.get("name") in slots and slots.get(f["name"]) not in (None, "")
    ]
    missing = [label(f) for f in missing_fields(task, slots)]
    parts = []
    if collected:
        parts.append("已填 " + "、".join(collected))
    if missing:
        parts.append("还差 " + "、".join(missing))
    return "；".join(parts)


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
    resumed: bool = False,
) -> AsyncGenerator[str, None]:
    missing = missing_fields(task, sess["slots"])

    if missing:
        fallback = prompts.followup_fallback(task, missing, fresh=fresh, retry=retry, resumed=resumed)
        # the model writes the guidance / follow-up itself; the template above is only a fallback
        text = ""
        if llm.available():
            async for delta in llm.chat_stream(
                prompts.followup_messages(sess, task, fresh=fresh, retry=retry, resumed=resumed)
            ):
                text += delta
                yield ev("token", {"text": delta})
        if not text.strip():
            log.info(
                "[followup] task=%s llm unavailable/failed -> template fallback (fresh=%s retry=%s resumed=%s)",
                task["id"],
                fresh,
                retry,
                resumed,
            )
            text = fallback
            async for chunk in _text_tokens(text):
                yield ev("token", {"text": chunk})
        sess["history"].append({"role": "assistant", "content": text})
        session_repo.trim_history(sess)
        yield ev("state", state_payload(sess, tasks_by_id))
        yield ev("done", {})
        return

    # ---- all required slots collected -> execute the task pipeline ---- #
    t0 = time.perf_counter()
    result: dict[str, Any] | None = None
    async for event, data in task_runner.run_pipeline(task, sess["slots"]):
        if event == "result":
            result = data
        else:
            yield ev(event, data)
    if result is None:
        result = {
            "ok": False,
            "response": None,
            "error": "任务没有配置可执行的步骤",
            "status": None,
            "mock": bool(task.get("mock", True)),
            "steps": [],
            "failed_step": None,
        }
    steps_summary = ", ".join(
        f"{s.get('name')}={'ok' if s.get('ok') else 'fail'}(status={s.get('status')}, attempts={s.get('attempts')})"
        for s in result.get("steps") or []
    )
    log.info(
        "[task_call] task=%s(%s) mock=%s ok=%s failed_step=%s duration=%.0fms steps=[%s] slots=%s",
        task["name"],
        task["id"],
        bool(task.get("mock", True)),
        result.get("ok"),
        result.get("failed_step"),
        (time.perf_counter() - t0) * 1000,
        steps_summary,
        json.dumps(sess["slots"], ensure_ascii=False),
    )
    yield ev(
        "result",
        {
            "ok": bool(result.get("ok")),
            "task_id": task["id"],
            "task_name": task["name"],
            "slots": sess["slots"],
            "response": result.get("response"),
            "error": result.get("error"),
            "status": result.get("status"),
            "mock": bool(result.get("mock", True)),
            "steps": result.get("steps") or [],
            "failed_step": result.get("failed_step"),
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
    # task finished -> drop any stored draft for it as well
    _parked_map(sess).pop(task["id"], None)
    sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
    yield ev("state", state_payload(sess, tasks_by_id))
    yield ev("done", {})


# --------------------------------------------------------------------------- #
# task exit: cancel / switch / chit-chat while collecting
# --------------------------------------------------------------------------- #


async def _cancel_turn(
    session_id: str,
    sess: dict[str, Any],
    task: dict[str, Any],
    tasks: list[dict[str, Any]],
    tasks_by_id: dict[str, dict[str, Any]],
    text: str,
    *,
    reply: str,
    source: str,
) -> AsyncGenerator[str, None]:
    """Exit the current task, reset the session to idle and confirm to the user."""
    reply = (reply or "").strip() or prompts.cancel_reply(task)
    _parked_map(sess).pop(task["id"], None)
    sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
    sess["history"].append({"role": "user", "content": text})
    sess["history"].append({"role": "assistant", "content": reply})
    session_repo.trim_history(sess)
    log.info("[exit] session=%s task=%s action=cancel source=%s", session_id, task["id"], source)
    yield ev("step", {"stage": "extracting", "status": "done", "label": f"已结束任务「{task['name']}」"})
    async for chunk in _text_tokens(reply):
        yield ev("token", {"text": chunk})
    yield ev("options", _task_options(tasks))
    yield ev("state", state_payload(sess, tasks_by_id))
    yield ev("done", {})


async def _park_turn(
    session_id: str,
    sess: dict[str, Any],
    task: dict[str, Any],
    tasks: list[dict[str, Any]],
    tasks_by_id: dict[str, dict[str, Any]],
    text: str,
    *,
    source: str = "llm",
) -> AsyncGenerator[str, None]:
    """Temporarily save the task's collected slots and go idle so it can be resumed later."""
    slots = dict(sess.get("slots") or {})
    saved = _park_task(sess, task, slots)
    sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
    if saved:
        reply = (
            f"已帮您把「{task['name']}」的办理进度暂存好啦～（{_parked_brief(task, slots)}）。"
            f"等您方便时直接说“继续办理{task['name']}”，我马上接着帮您办哦～"
        )
    else:
        reply = f"好的呀，先帮您暂停「{task['name']}」啦～需要时随时叫我哦。"
    sess["history"].append({"role": "user", "content": text})
    sess["history"].append({"role": "assistant", "content": reply})
    session_repo.trim_history(sess)
    log.info(
        "[park] session=%s task=%s saved=%s source=%s slots=%s",
        session_id,
        task["id"],
        saved,
        source,
        json.dumps(slots, ensure_ascii=False),
    )
    yield ev(
        "step",
        {
            "stage": "extracting",
            "status": "done",
            "label": f"已暂存「{task['name']}」的办理进度" if saved else f"已暂停「{task['name']}」",
        },
    )
    async for chunk in _text_tokens(reply):
        yield ev("token", {"text": chunk})
    yield ev("options", _task_options(tasks))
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
    llm_failed = False
    if llm.available():
        async for delta in llm.chat_stream(prompts.chat_messages(sess, text, tasks, search_results)):
            full += delta
            yield ev("token", {"text": delta})
        if not full.strip():
            llm_failed = True
    if not full.strip():
        full = prompts.chat_fallback_reply(text, tasks, llm_failed=llm_failed)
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
        current = tasks_by_id.get(sess.get("task_id") or "")
        if sess.get("phase") == "collect" and current and current["id"] != task["id"]:
            _park_task(sess, current, sess.get("slots") or {})
        restored = _take_parked(sess, task["id"])
        resumed = restored is not None
        sess.update(
            {
                "task_id": task["id"],
                "slots": merge_slots(task, restored or {}, {}),
                "phase": "collect",
                "fail_count": 0,
            }
        )
        sess["history"].append({"role": "user", "content": f"我要办理：{task['name']}"})
        yield ev(
            "step",
            {
                "stage": "routing",
                "status": "done",
                "label": f"已恢复「{task['name']}」的暂存进度" if resumed else f"已选择任务「{task['name']}」",
            },
        )
        yield ev("state", state_payload(sess, tasks_by_id))
        async for e in _guide_or_execute(sess, task, tasks_by_id, fresh=True, resumed=resumed):
            yield e
        return

    if not text:
        yield ev("error", {"message": "消息不能为空"})
        yield ev("done", {})
        return

    # 1) idle -> route to a task
    if sess.get("phase", "idle") != "collect":
        yield ev("step", {"stage": "routing", "status": "running", "label": "正在识别意图并匹配任务…"})
        decision: dict[str, Any] | None = None
        if llm.available():
            history = _history_text(sess)
            user_content = (f"最近对话：\n{history}\n\n" if history else "") + f"用户输入：{text}"
            decision = await llm.chat_json(
                prompts.routing_system(tasks, _parked_for_prompt(sess, tasks_by_id)), user_content
            )

        routed: str | None = None
        route_slots: dict[str, Any] = {}
        if decision is not None:
            # the model answered: trust its decision, never override it with keyword rules
            if decision.get("action") == "task" and decision.get("task_id") in tasks_by_id:
                routed = decision["task_id"]
                if isinstance(decision.get("slots"), dict):
                    route_slots = decision["slots"]
            elif decision.get("action") == "cancel":
                # the user wants to abandon a previously parked task -> drop its stored draft
                cancel_id = str(decision.get("task_id") or "")
                parked = _parked_map(sess)
                if cancel_id in parked:
                    item = parked.pop(cancel_id)
                    name = item.get("name") or cancel_id
                    reply = str(decision.get("reply") or "").strip() or (
                        f"好的，已取消暂存的「{name}」，不再为您保留之前的办理进度。"
                    )
                    sess["history"].append({"role": "user", "content": text})
                    sess["history"].append({"role": "assistant", "content": reply})
                    session_repo.trim_history(sess)
                    log.info("[park] session=%s dropped parked task=%s", session_id, cancel_id)
                    yield ev(
                        "step",
                        {"stage": "routing", "status": "done", "label": f"已取消暂存任务「{name}」"},
                    )
                    async for chunk in _text_tokens(reply):
                        yield ev("token", {"text": chunk})
                    yield ev("state", state_payload(sess, tasks_by_id))
                    yield ev("done", {})
                    return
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
        restored = _take_parked(sess, task["id"])
        resumed = restored is not None
        sess.update({"task_id": task["id"], "slots": {}, "phase": "collect", "fail_count": 0})
        sess["history"].append({"role": "user", "content": text})
        if decision is None and not route_slots:
            route_slots = rule_engine.rule_extract(task, text, {})
        sess["slots"] = merge_slots(task, restored or {}, route_slots)
        yield ev(
            "step",
            {
                "stage": "routing",
                "status": "done",
                "label": f"已恢复「{task['name']}」的暂存进度，继续办理" if resumed else f"已匹配任务「{task['name']}」",
            },
        )
        yield ev("state", state_payload(sess, tasks_by_id))
        async for e in _guide_or_execute(sess, task, tasks_by_id, fresh=True, resumed=resumed):
            yield e
        return

    # 3) collecting slots for the current task: the model understands the message and
    #    decides whether to keep collecting, exit the task, switch or chat
    task = tasks_by_id.get(sess.get("task_id") or "")
    if not task:
        sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
        reply = "当前任务已失效，请重新告诉我您想办理什么业务。"
        async for chunk in _text_tokens(reply):
            yield ev("token", {"text": chunk})
        yield ev("state", state_payload(sess, tasks_by_id))
        yield ev("done", {})
        return

    yield ev("step", {"stage": "extracting", "status": "running", "label": f"正在理解您关于「{task['name']}」的输入…"})
    decision: dict[str, Any] | None = None
    if llm.available():
        history = _history_text(sess)
        user_content = (f"最近对话：\n{history}\n\n" if history else "") + f"用户输入：{text}"
        decision = await llm.chat_json(
            prompts.collect_decision_system(
                task,
                sess["slots"],
                tasks,
                int(sess.get("fail_count") or 0),
                _parked_for_prompt(sess, tasks_by_id),
            ),
            user_content,
        )

    source = "llm"
    if decision is not None:
        action = str(decision.get("action") or "").strip().lower()
        raw_slots = decision.get("slots") if isinstance(decision.get("slots"), dict) else {}

        if action == "park":
            async for e in _park_turn(
                session_id, sess, task, tasks, tasks_by_id, text, source=source
            ):
                yield e
            return

        if action == "cancel":
            async for e in _cancel_turn(
                session_id,
                sess,
                task,
                tasks,
                tasks_by_id,
                text,
                reply=str(decision.get("reply") or ""),
                source=source,
            ):
                yield e
            return

        if action == "switch" and decision.get("task_id") in tasks_by_id and decision.get("task_id") != task["id"]:
            new_task = tasks_by_id[decision["task_id"]]
            parked_now = _park_task(sess, task, sess.get("slots") or {})
            restored = _take_parked(sess, new_task["id"])
            resumed = restored is not None
            new_slots = merge_slots(new_task, restored or {}, raw_slots)
            sess.update({"task_id": new_task["id"], "slots": new_slots, "phase": "collect", "fail_count": 0})
            sess["history"].append({"role": "user", "content": text})
            session_repo.trim_history(sess)
            log.info(
                "[exit] session=%s task=%s action=switch new_task=%s parked=%s resumed=%s source=%s",
                session_id,
                task["id"],
                new_task["id"],
                parked_now,
                resumed,
                source,
            )
            if resumed:
                label = f"已暂存「{task['name']}」，恢复「{new_task['name']}」的暂存进度"
            elif parked_now:
                label = f"已暂存「{task['name']}」的进度，切换到「{new_task['name']}」"
            else:
                label = f"已从「{task['name']}」切换到「{new_task['name']}」"
            yield ev("step", {"stage": "extracting", "status": "done", "label": label})
            yield ev("state", state_payload(sess, tasks_by_id))
            async for e in _guide_or_execute(sess, new_task, tasks_by_id, fresh=True, resumed=resumed):
                yield e
            return

        if action == "chat":
            parked_now = _park_task(sess, task, sess.get("slots") or {})
            sess.update({"phase": "idle", "task_id": None, "slots": {}, "fail_count": 0})
            log.info(
                "[exit] session=%s task=%s action=chat parked=%s source=%s",
                session_id,
                task["id"],
                parked_now,
                source,
            )
            yield ev(
                "step",
                {
                    "stage": "extracting",
                    "status": "done",
                    "label": (
                        f"已暂存「{task['name']}」的进度，进入闲聊 / 通用问答"
                        if parked_now
                        else f"已结束「{task['name']}」，进入闲聊 / 通用问答"
                    ),
                },
            )
            async for e in _chat_turn(session_id, sess, tasks, tasks_by_id, text):
                yield e
            return

        # action == "collect" (or unknown): trust the model's extraction, {} means nothing new
        extracted: dict[str, Any] = raw_slots
    else:
        source = "rules"
        # LLM unavailable or the call failed -> rule-based fallback
        if rule_engine.is_cancel(text):
            async for e in _cancel_turn(
                session_id,
                sess,
                task,
                tasks,
                tasks_by_id,
                text,
                reply="",
                source=source,
            ):
                yield e
            return
        extracted = rule_engine.rule_extract(task, text, sess["slots"], assume_answer=True)

    before = dict(sess["slots"])
    sess["slots"] = merge_slots(task, sess["slots"], extracted)
    new_slots = {k: v for k, v in sess["slots"].items() if before.get(k) != v}
    sess["fail_count"] = 0 if new_slots else int(sess.get("fail_count") or 0) + 1
    log.info(
        "[extract] session=%s task=%s source=%s new_slots=%s",
        session_id,
        task["id"],
        source,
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
