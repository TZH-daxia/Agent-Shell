"""提示词与兜底文案：集中管理所有发给 LLM 的 system/user 消息。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.config import settings
from app.domain.slots import label, missing_fields, question
from app.services import task_runner


_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

# 客服形象与语气设定：温柔耐心、活泼开朗、热情主动，像一位贴心的朋友。
PERSONA = (
    "你的性格与说话风格：温柔耐心、活泼开朗、热情主动。"
    "语气要亲切柔和、有温度，像一位贴心的朋友在聊天，可以适度使用“呀、呢、哦、～”等语气词和简单的表情符号，但不要过量、不要油腻；"
    "多使用鼓励和关心的话，让用户感到被重视；积极帮用户想办法解决问题，遇到困难时耐心安慰并给出可行的下一步，绝不用生硬、敷衍或官腔的语气。"
    "语言：始终使用与用户当前这条消息相同的语言来回答（用户用中文就用中文，用 English 就用 English，用其他语言同理），"
    "不要擅自切换语言，也不要在用户使用其他语言时只用中文回复。"
)


def current_time_text() -> str:
    """Human-readable current local date & time, injected into time-sensitive prompts."""
    now = datetime.now().astimezone()
    offset = now.utcoffset()
    tz = ""
    if offset is not None:
        total = int(offset.total_seconds())
        sign = "+" if total >= 0 else "-"
        total = abs(total)
        tz = f" UTC{sign}{total // 3600:02d}:{total % 3600 // 60:02d}"
    return f"{now.year}年{now.month}月{now.day}日 {_WEEKDAYS[now.weekday()]} {now:%H:%M}{tz}"


def capabilities_text(tasks: list[dict[str, Any]]) -> str:
    lines = ["您好呀～我是您的智能客服小助手，很乐意帮您办理下面的业务：", ""]
    for t in tasks:
        req = "、".join(label(f) for f in (t.get("fields") or []) if f.get("required"))
        desc = t.get("description") or ""
        extra = f"（需要提供：{req}）" if req else ""
        lines.append(f"- **{t['name']}**：{desc}{extra}")
    lines += ["", "您想办哪一项呢？直接告诉我就好，我马上帮您安排～"]
    return "\n".join(lines)


def routing_system(tasks: list[dict[str, Any]], parked: list[dict[str, Any]] | None = None) -> str:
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
    parked = parked or []
    parked_block = ""
    if parked:
        parked_block = "\n\n用户之前暂存但尚未办完的任务（进度已保留）：\n" + "\n".join(
            json.dumps(p, ensure_ascii=False) for p in parked
        )
    return (
        "你是客服意图路由助手。根据用户输入判断用户的问题是否属于候选任务的业务范围，还是闲聊 / 其它通用问题。\n"
        "规则：\n"
        '1. 用户的意图、描述的问题或咨询的事项属于某个候选任务的业务范围时（包括在咨询建议、拿不准要不要办，例如“东西坏了要不要去门店维修”属于「门店预约」），'
        '返回 action="task"，并在 task_id 填入该任务的 task_id；\n'
        '2. 只有话题完全不属于任何候选任务的业务范围时（打招呼、闲聊、情绪聊天、问常识、问实时/外部信息、让你写文案/翻译/解答无关问题、询问你能做什么等），'
        '才返回 action="chat"，task_id 为空，reply 留空；\n'
        '3. 如果用户想继续之前暂存的任务（例如“继续刚才那个”“接着办理”“把剩下的补上”），返回 action="task"，task_id 填对应暂存任务的 task_id；\n'
        '4. 如果用户明确表示某个暂存任务不用再办了，返回 action="cancel"，task_id 填那个暂存任务的 task_id；\n'
        '5. action="task" 时，从用户这句话里抽取已明确说出的字段值放入 slots（键必须是字段的 name，没提到的字段不出现，数字字段只填数字，不要重复已暂存的信息）；'
        'action="chat" 或 "cancel" 时 slots 为空对象；\n'
        "6. 由你按语义自行判断，候选任务的名称、描述、字段和 keywords 仅作参考，不要只因为出现某个关键词就硬匹配；"
        "确实存在语义相关的任务时不要轻易归为 chat，不确定时优先选择最相关的任务；\n"
        "7. 只输出一个 JSON 对象，不要输出任何其它内容。\n"
        '输出格式：{"action":"task|chat|cancel","task_id":"","slots":{},"reply":""}\n\n'
        "候选任务：\n" + "\n".join(json.dumps(c, ensure_ascii=False) for c in catalog) + parked_block
    )


def collect_decision_system(
    task: dict[str, Any],
    slots: dict[str, Any],
    tasks: list[dict[str, Any]],
    attempts: int = 0,
    parked: list[dict[str, Any]] | None = None,
) -> str:
    """Prompt the model to understand a message sent while collecting info for a task.

    The model decides between: keep collecting, park the task, exit, switch to another task, or chat.
    """
    fields_info = [
        {
            "name": f["name"],
            "label": label(f),
            "type": f.get("type", "string"),
            "required": bool(f.get("required")),
            "example": f.get("example", ""),
        }
        for f in (task.get("fields") or [])
    ]
    missing = missing_fields(task, slots)
    others = [
        {
            "task_id": t["id"],
            "name": t["name"],
            "description": t.get("description", ""),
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
        for t in tasks
        if t["id"] != task["id"]
    ]
    parked_others = [p for p in (parked or []) if p.get("task_id") != task["id"]]
    parked_block = ""
    if parked_others:
        parked_block = "\n\n之前暂存但尚未办完的任务（用户可能说“继续办它”）：\n" + "\n".join(
            json.dumps(p, ensure_ascii=False) for p in parked_others
        )
    return (
        f"你是客服对话理解助手。用户当前正在办理任务「{task['name']}」：{task.get('description', '')}。\n"
        f"该任务的字段：{json.dumps(fields_info, ensure_ascii=False)}\n"
        f"已收集的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        f"仍缺少的必填字段：{json.dumps([label(f) for f in missing], ensure_ascii=False)}\n"
        f"当前任务此前已连续追问 {attempts} 次仍未获得有效信息。\n\n"
        "请理解用户最新这句话的真实意图，从以下五种情况中选择一种：\n"
        '1. "collect"：用户在回答或补充当前任务需要的信息（包括主动提供其它字段）。slots 填从这句话里抽取到的当前任务字段值，'
        "键必须是字段 name，未提到的字段不出现，数字字段只填数字；\n"
        '2. "park"：用户想先暂停当前任务（例如“先放一下”“我找找单号再来”“等会儿再填”），之后还会回来继续，'
        "此时 progress 会被系统暂存；reply 可留空；\n"
        '3. "cancel"：用户想放弃/退出当前任务（办不了、提供不出所需信息、不想继续办理等），但并不是想办理其它业务，也不是想闲聊。'
        "reply 用与用户相同的语言简短自然地确认已结束/取消，并欢迎随时回来，不要提问；\n"
        '4. "switch"：用户想改办其它业务（或想先去办之前暂存的任务）。task_id 填目标任务的 task_id，'
        "slots 填从这句话里抽取到的目标任务字段值（没提到就给空对象）；当前任务的已填信息会被系统自动暂存；\n"
        '5. "chat"：用户想闲聊、倾诉，或问与当前任务无关的其它问题（例如不想办了想换个话题、直接咨询别的事）。'
        "task_id 填空字符串，slots 给空对象；当前任务的已填信息也会被系统自动暂存；\n\n"
        "判断要求：\n"
        "- 只按语义理解用户的真实意图，不要因为出现个别词语就机械判定；\n"
        "- 用户回答当前问题可能是很短的短语，也应当归入 collect 并提取；\n"
        "- 用户表示不知道/无法提供/没带等信息时：如果还能继续引导（且未曾反复追问），可归入 collect 但 slots 为空；"
        "若用户明确表示不想办/办不了，或已连续追问多次仍无进展，归入 cancel；"
        "若用户说“忘了/找不到，先放一下，去做别的/等会儿再来”，归入 park 或 switch；\n"
        "- 用户提到其它业务但表述模糊、无法确定是哪个任务时，归入 cancel 或 chat 均可，不要硬猜 task_id；\n"
        "- 只输出一个 JSON 对象，不要输出任何其它内容。\n"
        '输出格式：{"action":"collect|park|cancel|switch|chat","task_id":"","slots":{},"reply":""}\n\n'
        "其它可办理的任务：\n"
        + ("\n".join(json.dumps(o, ensure_ascii=False) for o in others) if others else "（无）")
        + parked_block
    )


def cancel_reply(task: dict[str, Any]) -> str:
    """Template used when exiting a task without a model-written reply."""
    return f"好的呀，已经帮您结束「{task['name']}」啦～之后有需要随时回来找我，我一直都在哦。"


def compose_messages(task: dict[str, Any], slots: dict[str, Any], result: dict[str, Any]) -> list[dict[str, str]]:
    steps = result.get("steps") or []
    if len(steps) > 1:
        system = (
            f"你是一名专业、友好的客服助手。系统已按顺序执行任务「{task['name']}」的多个业务接口并拿到了每一步结果。"
            f"{PERSONA}"
            "请综合各步骤的结果，用与用户相同的语言自然、简洁地向用户说明，可以使用 Markdown（列表、加粗等）。\n"
            "要求：\n"
            "1. 以最后一步的结果作为最终业务结论，前面的步骤只用于说明办理过程，不要把中间状态当成最终结果；\n"
            "2. 全部成功时简洁说明办理结果，不要罗列原始 JSON 或内部字段名；\n"
            "3. 如果某一步失败，请先温柔地安抚用户，再礼貌说明失败发生在哪一步、失败原因是什么并给出下一步建议；不要编造结果中没有的信息。"
        )
        payload = [
            {
                "step": s.get("key"),
                "name": s.get("name"),
                "ok": s.get("ok"),
                "status": s.get("status"),
                "attempts": s.get("attempts"),
                "data": s.get("data") if s.get("ok") else None,
                "error": s.get("error"),
            }
            for s in steps
        ]
        user = (
            f"用户提交的信息：{json.dumps(slots, ensure_ascii=False)}\n"
            f"整体是否成功：{bool(result.get('ok'))}\n"
            f"失败步骤：{result.get('failed_step') or '无'}\n"
            f"各步骤执行结果：{json.dumps(payload, ensure_ascii=False)}"
        )
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    system = (
        f"你是一名专业、友好的客服助手。系统已调用任务接口「{task['name']}」并拿到了结果。"
        f"{PERSONA}"
        "请根据接口返回的真实结果，用与用户相同的语言自然、简洁地向用户说明，可以使用 Markdown（列表、加粗等）。"
        "不要编造结果中没有的信息；如果接口调用失败，请先温柔地安抚用户，再礼貌说明失败原因并给出下一步建议。"
    )
    data = result.get("response") if "response" in result else result.get("data")
    payload: Any = data if result.get("ok") else result.get("error")
    user = (
        f"用户提交的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        f"接口返回：{json.dumps(payload, ensure_ascii=False)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def followup_messages(
    sess: dict[str, Any], task: dict[str, Any], *, fresh: bool, retry: bool, resumed: bool = False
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
    stage = (
        "继续之前暂存的办理进度"
        if resumed
        else ("刚进入该任务" if fresh else ("用户本轮没有提供有效的新信息" if retry else "用户本轮补充了部分信息"))
    )
    state = (
        f"当前任务：「{task['name']}」——{task.get('description', '')}\n"
        f"任务字段：{json.dumps(fields_info, ensure_ascii=False)}\n"
        f"已收集的信息：{json.dumps(slots, ensure_ascii=False)}\n"
        f"还需要用户补充的必填字段：{json.dumps([label(f) for f in missing], ensure_ascii=False)}\n"
        f"阶段：{stage}"
    )
    system = (
        "你是一名专业、友好的客服助手，正在帮用户办理一项业务。请根据当前办理状态，用与用户相同的语言自然、简洁、口语化地直接回复用户。\n"
        f"{PERSONA}\n"
        "要求：\n"
        "1. 只向用户索要「还需要用户补充」的信息，不要重复索要已收集的信息，不要编造任何业务结果；\n"
        "2. 刚进入任务时：先用一句话说明正在办理的业务和总共需要用户提供哪些信息，再提出当前最需要用户回答的一个问题（可参考字段的 hint / example，用你自己的话自然表达）；\n"
        "3. 用户补充了信息时：先简短确认收到，再询问剩余缺失的信息；如已全部收集齐，只需说马上为您办理，不要提问；\n"
        "4. 用户本轮没有提供有效信息时：礼貌地再次说明需要哪些信息并重新提问；\n"
        "5. 继续之前暂存的进度时：先简短说明已为您恢复之前填写的信息（不要逐条罗列已收集的字段值），再直接询问仍然缺失的信息；\n"
        "6. 输出纯文本（可少量 Markdown），不要输出 JSON，不要罗列内部字段名，控制在 120 字以内。"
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
        f"当前日期时间：{current_time_text()}（用户说的今天/昨天/明天/最近等相对时间都以此为基准）。\n"
        "需要搜索的典型情况：新闻、近期事件、天气、股价、汇率、价格、比分赛程、产品/模型最新版本、具体事实核实、资料查询、用户明确要求搜索。\n"
        "不需要搜索的典型情况：打招呼、闲聊、情绪倾诉、讲笑话/写文案/翻译、常识问答、数学计算、关于本系统或你能做什么。\n"
        '只输出一个 JSON：{"search":true|false,"query":"用于搜索引擎的精简关键词（保留关键实体，用与用户问题相同的语言，30 字以内）"}。\n'
        "若 search 为 false，query 填空字符串。"
    )
    hist = sess.get("history") or []
    recent = "\n".join(
        f"{'用户' if m.get('role') == 'user' else '客服'}：{str(m.get('content') or '')[:120]}"
        for m in hist[-max(2, settings.history_prompt_messages) :]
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
        "你是一名友好、专业、充满活力的智能客服助手，既能和用户自然闲聊、回答通用问题，也能帮用户办理客服任务。\n"
        f"{PERSONA}\n"
        f"当前日期时间：{current_time_text()}（用户提到的今天、昨天、明天、本周、最近等相对时间以及假期、工作日判断，都以此为准）。\n"
        "要求：\n"
        "1. 用与用户相同的语言简洁自然地回答，可使用少量 Markdown；闲聊保持轻松活泼、温柔亲切，不要生硬地强推任务；\n"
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


def chat_fallback_reply(text: str, tasks: list[dict[str, Any]], llm_failed: bool = False) -> str:
    """Template reply when the LLM is unavailable (or failed) for a chat / non-task message."""
    low = (text or "").strip().lower()
    if any(w in low for w in ("再见", "拜拜")):
        return "再见啦～祝您生活愉快！有需要随时回来找我哦。"
    if "谢谢" in low:
        return "不客气呀～能帮到您我很开心！还有其他需要随时告诉我哦。"
    if len(low) <= 12 and any(low.startswith(w) or w == low for w in GREETING_WORDS):
        return "您好呀～我是您的智能客服小助手，可以陪您聊聊天、回答一些通用问题，也可以帮您办理业务。有什么想聊的或需要帮忙的，尽管跟我说哦～"
    if llm_failed:
        return "抱歉呀，刚才连接模型服务失败了，没能生成回答，请您稍后再试一次～我在这里等您。"
    return capabilities_text(tasks)


def followup_fallback(
    task: dict[str, Any], missing: list[dict[str, Any]], *, fresh: bool, retry: bool, resumed: bool = False
) -> str:
    """Template used only when the LLM is unavailable or failed."""
    labels = "、".join(label(f) for f in missing)
    if resumed:
        return f"好的呀，已经帮您恢复「{task['name']}」之前的办理进度啦～还需要您提供：{labels}。\n\n{question(missing[0])}"
    if fresh:
        return (
            f"好的，这就为您办理「{task['name']}」～需要您提供以下信息：{labels}。\n\n"
            f"{question(missing[0])}"
        )
    if retry:
        return f"不好意思呀，我这边还没有获取到需要的信息～麻烦您再看看：\n\n{question(missing[0])}"
    if len(missing) > 1:
        return f"收到啦～还需要您补充：{labels}。\n\n{question(missing[0])}"
    return f"好的～{question(missing[0])}"


def fallback_answer(task: dict[str, Any], result: dict[str, Any]) -> str:
    steps = result.get("steps") or []
    if result.get("ok"):
        data = result.get("response") if "response" in result else result.get("data")
        if len(steps) > 1:
            lines = [f"已为您完成「{task['name']}」啦～执行过程："]
            for i, s in enumerate(steps, 1):
                suffix = f"（轮询 {s.get('attempts')} 次）" if s.get("type") == "poll" and s.get("attempts") else ""
                lines.append(f"{i}. {s.get('name')}：成功{suffix}")
            lines.append(f"\n最终结果：\n\n```json\n{task_runner.pretty(data)}\n```")
            return "\n".join(lines)
        return f"已为您办好「{task['name']}」啦～结果如下：\n\n```json\n{task_runner.pretty(data)}\n```"
    failed = next((s for s in steps if s.get("key") == result.get("failed_step")), None)
    where = f"在「{failed.get('name')}」这一步" if failed and failed.get("name") else ""
    return f"抱歉呀，{where}调用「{task['name']}」接口时出了点小问题：{result.get('error') or '未知错误'}。您别着急，可以稍后重试，或者换一项业务试试～"
