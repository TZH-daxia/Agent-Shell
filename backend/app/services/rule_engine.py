"""规则兜底引擎：在未配置 LLM 或 LLM 调用失败时提供关键词路由与正则/分段抽取。"""

from __future__ import annotations

import re
from typing import Any

from app.domain.slots import coerce, label, present

CANCEL_WORDS = ("取消", "算了", "不用了", "不办了", "退出", "重新选择", "换个任务", "返回")
FILLER_WORDS = {"嗯", "哦", "好的", "好", "谢谢", "知道了", "行", "ok", "OK"}
# Phrases meaning the user cannot provide the requested information (rule fallback only).
NO_INFO_WORDS = (
    "不知道", "不记得", "记不清", "想不起来", "不清楚", "忘了", "忘记了",
    "找不到", "提供不了", "给不了", "办不了", "没带", "没有", "查不到", "说不清",
)
SEARCH_HINT_WORDS = (
    "搜索", "搜一下", "查一下", "查查", "最新", "新闻", "今天", "今日", "现在", "实时",
    "天气", "股价", "汇率", "价格", "多少钱", "比分", "赛程", "发布", "版本", "最近", "今年", "热搜",
)


def is_cancel(text: str) -> bool:
    t = (text or "").strip()
    if t in CANCEL_WORDS:
        return True
    return len(t) <= 8 and any(w in t for w in CANCEL_WORDS)


def needs_search(text: str) -> bool:
    """Heuristic used only when the LLM search-decision call is unavailable."""
    low = (text or "").lower()
    return any(w in low for w in SEARCH_HINT_WORDS)


def _norm(text: str) -> str:
    return (text or "").lower().strip()


def _is_no_info(text: str) -> bool:
    """True when the utterance only says the user cannot provide the information."""
    t = (text or "").strip()
    return bool(t) and any(w in t for w in NO_INFO_WORDS)


def rule_route(text: str, tasks: list[dict[str, Any]]) -> str | None:
    """Score tasks by name / keywords / field labels and return the best matching task id."""
    low = _norm(text)
    if not low:
        return None
    best_id, best_score, best_pos = None, 0, 10**9
    for t in tasks:
        score = 0
        pos = 10**9
        name = _norm(t.get("name") or "")
        if name and name in low:
            score += 6
            pos = min(pos, low.find(name))
        for i in range(max(0, len(name) - 1)):
            chunk = name[i : i + 2]
            if len(chunk) == 2 and chunk in low:
                score += 2
                pos = min(pos, low.find(chunk))
        for kw in t.get("keywords") or []:
            k = _norm(str(kw))
            if k and k in low:
                score += 4
                pos = min(pos, low.find(k))
        for f in t.get("fields") or []:
            field_label = _norm(label(f))
            if len(field_label) >= 2 and field_label in low:
                score += 2
                pos = min(pos, low.find(field_label))
        if score > best_score or (score == best_score and score > 0 and pos < best_pos):
            best_id, best_score, best_pos = t["id"], score, pos
    return best_id if best_score >= 2 else None


def _example_pattern(example: str) -> str | None:
    example = (example or "").strip()
    if not example or not example.isascii():
        return None
    out = []
    for ch in example:
        if ch.isdigit():
            out.append(r"\d")
        elif ch.isalpha():
            out.append(r"[A-Za-z]")
        else:
            out.append(re.escape(ch))
    return "".join(out)


def _overlaps(span: tuple[int, int], used: list[tuple[int, int]]) -> bool:
    s, e = span
    return any(not (e <= us or s >= ue) for us, ue in used)


def _assign_free_segments(
    missing: list[dict[str, Any]], free: list[str], assign, *, allow_positional: bool = True
) -> None:
    remaining = list(missing)
    pool = list(free)

    def drop(field: dict[str, Any], seg: str | None = None) -> None:
        if field in remaining:
            remaining.remove(field)
        if seg is not None and seg in pool:
            pool.remove(seg)

    # number fields: grab a standalone number from free segments first
    for f in [x for x in remaining if x.get("type") == "number"]:
        for seg in pool:
            m = re.search(r"(?<![A-Za-z0-9])-?\d+(?:\.\d+)?", seg)
            if m and (re.search(r"(元|块|金额|费用|价格|钱)", seg) or not re.search(r"[\u4e00-\u9fff]", seg)):
                if assign(f, m.group(0)):
                    drop(f, seg)
                break

    # full label appears inside a segment
    for seg in list(pool):
        for f in list(remaining):
            field_label = label(f)
            if field_label and field_label in seg:
                if assign(f, seg.replace(field_label, "").strip(" 是为叫:：")):
                    drop(f, seg)
                break

    # phone cue
    for seg in list(pool):
        if re.search(r"(手机|电话)", seg):
            for f in list(remaining):
                if re.search(r"(手机|电话)", label(f)) or "phone" in f["name"].lower() or "mobile" in f["name"].lower():
                    m = re.search(r"1\d{10}", seg)
                    if assign(f, m.group(0) if m else seg):
                        drop(f, seg)
                    break

    # name cue
    for seg in list(pool):
        if re.match(r"^(我叫|我是|叫我|姓名|名字)", seg):
            for f in list(remaining):
                if "名" in label(f) or f["name"].lower() in ("name", "username", "contact"):
                    val = re.sub(r"^(我叫|我是|叫我|姓名是?|名字是?|叫)\s*", "", seg).strip()
                    if assign(f, val):
                        drop(f, seg)
                    break

    # time cue (also stitch split pieces like "明天下午 3 点")
    for seg in list(pool):
        if re.search(r"(点|明天|今天|后天|上午|下午|周[一二三四五六日天]|星期)", seg):
            for f in list(remaining):
                if "时间" in label(f) or "time" in f["name"].lower() or "date" in f["name"].lower():
                    val = seg
                    idx = pool.index(seg)
                    extra: list[str] = []
                    j = idx + 1
                    while j < len(pool) and re.match(r"^(\d+|[点分秒时号日])$", pool[j]):
                        extra.append(pool[j])
                        j += 1
                    if extra:
                        val = seg + "".join(extra)
                    if assign(f, val):
                        for e in extra:
                            drop(f, e)
                        drop(f, seg)
                    break

    # reason cue: "原因：xxx" / "原因 质量问题"
    for seg in list(pool):
        if re.search(r"(原因|理由)", seg):
            for f in list(remaining):
                if "原因" in label(f) or "reason" in f["name"].lower():
                    rest = re.sub(r"^(原因|理由)\s*(是|为|:)?\s*", "", seg).strip()
                    if not rest or rest in ("是", "为"):
                        idx = pool.index(seg)
                        if idx + 1 < len(pool):
                            nxt = pool[idx + 1]
                            if assign(f, nxt):
                                drop(f, nxt)
                                drop(f, seg)
                            break
                        continue
                    if assign(f, rest):
                        drop(f, seg)
                    break

    # positional leftovers (only when there is enough evidence to map in order)
    if allow_positional and remaining and len(pool) >= len(remaining):
        for f, seg in zip(list(remaining), list(pool)):
            if f.get("type") == "number":
                m = re.search(r"(?<![A-Za-z0-9])-?\d+(?:\.\d+)?", seg)
                if m and assign(f, m.group(0)):
                    drop(f, seg)
            elif assign(f, seg):
                drop(f, seg)


def rule_extract(
    task: dict[str, Any], text: str, slots: dict[str, Any], assume_answer: bool = False
) -> dict[str, Any]:
    """Extract field values from free text using labels, example shapes and positional cues."""
    fields = task.get("fields") or []
    result: dict[str, Any] = {}
    used: list[tuple[int, int]] = []

    def assign(field: dict[str, Any], raw: Any, span: tuple[int, int] | None = None) -> bool:
        value = coerce(field, raw)
        if value is None:
            return False
        result[field["name"]] = value
        if span:
            used.append(span)
        return True

    # 1) explicit "label: value" / "name=value" matches
    for f in fields:
        name = f["name"]
        field_label = label(f)
        candidates = []
        if field_label:
            candidates.append(re.compile(re.escape(field_label) + r"\s*(?:是|为|叫|:|：)?\s*([^\s,，。;；、]+)"))
        candidates.append(re.compile(re.escape(name) + r"\s*(?:is|=|:|：)?\s*([^\s,，。;；、]+)", re.I))
        for pattern in candidates:
            m = pattern.search(text)
            if m and not _overlaps(m.span(1), used):
                if assign(f, m.group(1), (m.start(), m.end(1))):
                    break

    def missing_fields_now() -> list[dict[str, Any]]:
        known = {**(slots or {}), **result}
        return [f for f in fields if f.get("required") and not present(known.get(f["name"]))]

    # 2) remaining string fields: exploit the ascii "example" shape (e.g. SF12345678, 13800138000)
    for f in missing_fields_now():
        if f.get("type") != "string":
            continue
        pat = _example_pattern(str(f.get("example") or ""))
        if not pat:
            continue
        for m in re.finditer(pat, text):
            if not _overlaps(m.span(0), used):
                s, e = m.span(0)
                while s > 0 and text[s - 1] not in ",，、;；\n \t":
                    s -= 1
                while e < len(text) and text[e] not in ",，、;；\n \t":
                    e += 1
                if assign(f, m.group(0), (s, e)):
                    break

    # 3) free segments: blank out consumed spans, then match remaining fields token by token
    missing = missing_fields_now()
    if not missing or _is_no_info(text):
        return result
    filled = text
    for s, e in sorted(used, reverse=True):
        filled = filled[:s] + "，" + filled[e:]
    tokens = [t.strip() for t in re.split(r"[,，、;；\n\s]+", filled) if t.strip()]
    tokens = [t for t in tokens if not _is_no_info(t)]
    if len(missing) == 1 and not tokens:
        tokens = [text.strip()]
    if assume_answer and len(tokens) == 1 and tokens[0] not in FILLER_WORDS and not _is_no_info(tokens[0]):
        # the assistant just asked for the first missing field -> treat a bare reply as its answer
        if not any(k in result for k in [f["name"] for f in missing]) and assign(missing[0], tokens[0]):
            return result
    _assign_free_segments(missing, tokens, assign, allow_positional=assume_answer)
    return result
