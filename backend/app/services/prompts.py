"""提示词与兜底文案：集中管理所有发给 LLM 的 system/user 消息。"""

from __future__ import annotations

import json
from typing import Any

from app.config import settings
from app.domain.slots import label, missing_fields, question
from app.services import task_runner


def capabilities_text(tasks: list[dict[str, Any]]) -> str:
    lines = ["您好，我是智能客服助手，目前可以帮您办理以下业务：", ""]
    for t in tasks:
        req = "、".join(label(f) for f in (t.get("fields") or []) if f.get("required"))
        desc = t.get("description") or ""
        extra = f"（需要提供：{req}）" if req else ""
        lines.append(f"- **{t['name']}**：{desc}{extra}")
    lines += ["", "请告诉我您想办理哪一项，或直接描述您的问题。"]
    return "\n".join(lines)


def routing_system(tasks: list[dict[str, Any]]) -> str:
    catalog = []
    for t in tasks:
        catalog.append(
            {
                "task_id": t["id"],
                "name": t["name"],
                "description": t.get("description", ""),
                "keywords": t.get("keywords") or [],
                "fields": [
                    {
                        "name": f["name"],
                        "label": label(f),
                        "type": f.get("type", "string"),
                        "required": bool(f.get("required")),
                        "example": f.get("example", ""),
                    }
                    for f in (t.get("fields") or [])
                ],
            }
        )
    return (
        "你是客服意图路由助手。根据用户输入判断用户是想办理候选任务之一，还是闲聊 / 其他通用问题。\n"
        "规则：\n"
        '1. 用户明确想办理某个候选任务时，返回 action="task"，并在 task_id 填入该任务的 task_id；\n'
        '2. 其余情况（打招呼、闲聊、情绪交流、问常识、问实时/外部信息、让你写文案/翻译/解答问题、询问你能做什么等）一律返回 action="chat"，task_id 为空，reply 留空；\n'
        '3. action="task" 时，从用户这句话里抽取已明确说出的字段值放入 slots（键必须是字段的 name，没提到的字段不出现，数字字段只填数字）；action="chat" 时 slots 为空对象；\n'
        "4. 由你按语义自行判断，候选任务的名称、描述、字段和 keywords 仅作参考，不要只因为出现某个关键词就硬匹配；\n"
        "5. 只输出一个 JSON 对象，不要输出任何其它内容。\n"
        '输出格式：{"action":"task|chat","task_id":"","slots":{},"reply":""}\n\n'
        "候选任务：\n" + "\n".join(json.dumps(c, ensure_ascii=False) for c in catalog)
    )


def extract_system(task: dict[str, Any], slots: dict[str, Any]) -> str:
    fields = [
        {
            "name": f["name"],
            "label": label(f),
            "type": f.get("type", "string"),
            "required": bool(f.get("required")),
            "example": f.get("example", ""),
            "question": question(f),
        }
        for f in (task.get("fields") or [])
    ]
    return (
        f"你是信息抽取助手。当前正在办理任务「{task['name']}」：{task.get('description', '')}。\n"
        f"需要收集的字段：{json.dumps(fields, ensure_ascii=False)}\n"
        f"已经收集到的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        '请从用户最新输入中抽取属于这些字段的值，只输出 JSON：{"slots":{"字段name":"值"}}。\n'
        "规则：只返回用户本轮明确说出的字段；数字字段只返回数字；不要编造；没有可抽取的内容时返回 {\"slots\":{}}。"
    )


def compose_messages(task: dict[str, Any], slots: dict[str, Any], result: dict[str, Any]) -> list[dict[str, str]]:
    system = (
        f"你是一名专业、友好的客服助手。系统已调用任务接口「{task['name']}」并拿到了结果。"
        "请根据接口返回的真实结果，用中文自然、简洁地向用户说明，可以使用 Markdown（列表、加粗等）。"
        "不要编造结果中没有的信息；如果接口调用失败，请礼貌说明失败原因并给出下一步建议。"
    )
    payload: Any = result.get("data") if result.get("ok") else result.get("error")
    user = (
        f"用户提交的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        f"接口返回：{json.dumps(payload, ensure_ascii=False)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def followup_messages(
    sess: dict[str, Any], task: dict[str, Any], *, fresh: bool, retry: bool
) -> list[dict[str, str]]:
    """Prompt the model to write the guidance / follow-up question itself."""
    slots = sess.get("slots") or {}
    missing = missing_fields(task, slots)
    fields_info = [
        {
            "name": f["name"],
            "label": label(f),
            "required": bool(f.get("required")),
            "hint": question(f),
            "example": f.get("example", ""),
        }
        for f in (task.get("fields") or [])
    ]
    stage = "刚进入该任务" if fresh else ("用户本轮没有提供有效的新信息" if retry else "用户本轮补充了部分信息")
    state = (
        f"当前任务：「{task['name']}」——{task.get('description', '')}\n"
        f"任务字段：{json.dumps(fields_info, ensure_ascii=False)}\n"
        f"已收集的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        f"还需要用户补充的必填字段：{json.dumps([label(f) for f in missing], ensure_ascii=False)}\n"
        f"阶段：{stage}"
    )
    system = (
        "你是一名专业、友好的客服助手，正在帮用户办理一项业务。请根据当前办理状态，用自然、简洁、口语化的中文直接回复用户。\n"
        "要求：\n"
        "1. 只向用户索要「还需要用户补充」的信息，不要重复索要已收集的信息，不要编造任何业务结果；\n"
        "2. 刚进入任务时：先用一句话说明正在办理的业务和总共需要用户提供哪些信息，再提出当前最需要用户回答的一个问题（可参考字段的 hint / example，用你自己的话自然表达）；\n"
        "3. 用户补充了信息时：先简短确认收到，再询问剩余缺失的信息；如已全部收集齐，只需说马上为您办理，不要提问；\n"
        "4. 用户本轮没有提供有效信息时：礼貌地再次说明需要哪些信息并重新提问；\n"
        "5. 输出纯文本（可少量 Markdown），不要输出 JSON，不要罗列内部字段名，控制在 120 字以内。"
    )
    msgs: list[dict[str, str]] = [{"role": "system", "content": system + "\n\n" + state}]
    for m in (sess.get("history") or [])[-max(2, settings.history_prompt_messages) :]:
        msgs.append(
            {
                "role": "user" if m.get("role") == "user" else "assistant",
                "content": str(m.get("content") or "")[:300],
            }
        )
    return msgs


def chat_search_decision_messages(sess: dict[str, Any], text: str) -> tuple[str, str]:
    """Ask the model whether answering this chit-chat / general question needs a web search."""
    system = (
        "你是一个判断是否需要联网搜索的助手。根据用户最新这句话，判断回答它是否需要联网搜索获取实时或外部信息。\n"
        "需要搜索的典型情况：新闻、近期事件、天气、股价、汇率、价格、比分赛程、产品/模型最新版本、具体事实核实、资料查询、用户明确要求搜索。\n"
        "不需要搜索的典型情况：打招呼、闲聊、情绪倾诉、讲笑话/写文案/翻译、常识问答、数学计算、关于本系统或你能做什么。\n"
        '只输出一个 JSON：{"search":true|false,"query":"用于搜索引擎的精简关键词（保留关键实体，中文为主，30 字以内）"}。\n'
        "若 search 为 false，query 填空字符串。"
    )
    hist = sess.get("history") or []
    recent = "\n".join(
        f"{'用户' if m.get('role') == 'user' else '客服'}：{str(m.get('content') or '')[:120]}" for m in hist[-4:]
    )
    user = (f"最近对话：\n{recent}\n\n" if recent else "") + f"用户输入：{text}"
    return system, user


def chat_messages(
    sess: dict[str, Any],
    text: str,
    tasks: list[dict[str, Any]],
    search_results: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Messages for a chit-chat / general Q&A turn, optionally grounded on web search results."""
    catalog = "\n".join(f"- {t['name']}：{t.get('description', '')}" for t in tasks)
    system = (
        "你是一名友好、专业的智能客服助手，既能和用户自然闲聊、回答通用问题，也能帮用户办理客服任务。\n"
        "要求：\n"
        "1. 用中文简洁自然地回答，可使用少量 Markdown；闲聊保持轻松友好，不要生硬地强推任务；\n"
        "2. 如果用户询问你能做什么，可以说明你可以陪聊、回答常识问题，也可以办理下列任务；其他情况下不要主动罗列任务清单；\n"
        f"3. 你可以办理的任务：\n{catalog}\n"
        "4. 不要输出内部字段名或 JSON，不要假装调用过任务接口，不要编造实时信息；不知道就如实说。"
    )
    results = search_results or []
    if results:
        compact = [
            {
                "idx": i + 1,
                "title": r.get("title") or "",
                "url": r.get("url") or "",
                "site": r.get("site_name"),
                "date": r.get("date"),
                "summary": (r.get("summary") or r.get("snippet") or "")[:800],
            }
            for i, r in enumerate(results)
        ]
        system += (
            "\n\n以下是为用户问题联网搜索到的结果（JSON）：\n"
            + json.dumps(compact, ensure_ascii=False)
            + "\n请基于这些结果回答：在相关句子后用 [编号] 标注引用，并在回答末尾用「参考来源」列出对应链接（Markdown 链接）；"
            "不要编造结果中没有的信息；若结果与问题无关或不足以回答，请如实说明并基于常识谨慎作答。"
        )
    msgs: list[dict[str, str]] = [{"role": "system", "content": system}]
    for m in (sess.get("history") or [])[-max(2, settings.history_prompt_messages) :]:
        msgs.append(
            {
                "role": "user" if m.get("role") == "user" else "assistant",
                "content": str(m.get("content") or "")[:500],
            }
        )
    msgs.append({"role": "user", "content": text})
    return msgs


GREETING_WORDS = (
    "你好", "您好", "在吗", "在不在", "嗨", "哈喽", "hello", "hi", "早上好", "上午好", "下午好", "晚上好", "谢谢", "再见", "拜拜",
)


def chat_fallback_reply(text: str, tasks: list[dict[str, Any]]) -> str:
    """Template reply when the LLM is unavailable for a chat / non-task message."""
    low = (text or "").strip().lower()
    if any(w in low for w in ("再见", "拜拜")):
        return "再见，祝您生活愉快！有需要随时来找我。"
    if "谢谢" in low:
        return "不客气～有需要随时找我。也可以告诉我您想办理的业务，我可以帮您处理。"
    if len(low) <= 12 and any(low.startswith(w) or w == low for w in GREETING_WORDS):
        return "您好呀～我是智能客服助手，可以陪您聊天、回答一些通用问题，也可以帮您办理业务。有什么想聊的或需要帮忙的吗？"
    return capabilities_text(tasks)


def followup_fallback(task: dict[str, Any], missing: list[dict[str, Any]], *, fresh: bool, retry: bool) -> str:
    """Template used only when the LLM is unavailable or failed."""
    labels = "、".join(label(f) for f in missing)
    if fresh:
        return (
            f"好的，为您办理「{task['name']}」。这需要您提供以下信息：{labels}。\n\n"
            f"{question(missing[0])}"
        )
    if retry:
        return f"抱歉，我还没获取到需要的信息。\n\n{question(missing[0])}"
    if len(missing) > 1:
        return f"收到。还需要您补充：{labels}。\n\n{question(missing[0])}"
    return question(missing[0])


def fallback_answer(task: dict[str, Any], result: dict[str, Any]) -> str:
    if result.get("ok"):
        data = result.get("data")
        return f"已为您完成「{task['name']}」，结果如下：\n\n```json\n{task_runner.pretty(data)}\n```"
    return f"抱歉，调用「{task['name']}」接口时出现了问题：{result.get('error') or '未知错误'}。请稍后重试，或换个任务试试。"
