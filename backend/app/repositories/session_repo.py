"""会话状态的数据访问层：当前存放在进程内存中。

结构：{session_id: {"phase", "task_id", "slots", "history", "fail_count"}}
后续要支持重启不丢 / 多实例部署时，把这里替换成 Redis 或 MongoDB 即可。
"""

from __future__ import annotations

import copy
from typing import Any

from app.config import settings

_sessions: dict[str, dict[str, Any]] = {}


def get_session(session_id: str) -> dict[str, Any]:
    sess = _sessions.get(session_id)
    if sess is None:
        sess = {"phase": "idle", "task_id": None, "slots": {}, "history": [], "fail_count": 0}
        _sessions[session_id] = sess
    return sess


def reset_session(session_id: str) -> None:
    _sessions.pop(session_id, None)


def snapshot_slots(sess: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(sess.get("slots") or {})


def trim_history(sess: dict[str, Any]) -> None:
    """Keep only the most recent N messages of history (default 12 = 6 turns)."""
    hist = sess.get("history") or []
    limit = max(2, settings.history_max_messages)
    if len(hist) > limit:
        sess["history"] = hist[-limit:]
