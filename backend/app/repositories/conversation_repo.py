"""对话存储层：把每轮对话完整落盘，便于按时间检索与回放。

目录：backend/data/conversations/
文件：<YYYYMMDD-HHMMSS>_<session_id>.jsonl  （会话首轮时创建，文件名带开始时间戳）
内容：每行一轮对话的 JSON 记录（用户输入、路由/抽取步骤、槽位状态、接口结果、助手回复、耗时、错误）
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import CONVERSATIONS_DIR

_lock = threading.Lock()
_session_files: dict[str, Path] = {}

_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]")


def _safe_session_id(session_id: str) -> str:
    return (_SAFE_RE.sub("_", session_id or "unknown"))[:48] or "unknown"


def _file_for(session_id: str) -> Path:
    path = _session_files.get(session_id)
    if path is not None:
        return path
    CONVERSATIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = CONVERSATIONS_DIR / f"{stamp}_{_safe_session_id(session_id)}.jsonl"
    n = 1
    while candidate.exists() and session_id not in _session_files:
        # 同一秒内同一 session 重复创建（极少数情况）：追加序号避免覆盖
        candidate = CONVERSATIONS_DIR / f"{stamp}-{n}_{_safe_session_id(session_id)}.jsonl"
        n += 1
    _session_files[session_id] = candidate
    return candidate


def append_turn(session_id: str, record: dict[str, Any]) -> Path:
    """Append one turn record (JSON line) to the session's conversation file."""
    entry = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), **record}
    with _lock:
        path = _file_for(session_id)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def end_session(session_id: str) -> None:
    """Forget the file mapping on session reset (next turn starts a new timestamped file)."""
    _session_files.pop(session_id, None)


def list_sessions(date: str | None = None) -> list[dict[str, Any]]:
    """List conversation files, newest first. `date` is optional YYYY-MM-DD (or YYYYMMDD)."""
    if not CONVERSATIONS_DIR.exists():
        return []
    prefix = None
    if date:
        prefix = date.replace("-", "")
        if not re.fullmatch(r"\d{8}", prefix):
            prefix = None
    out: list[dict[str, Any]] = []
    for path in sorted(CONVERSATIONS_DIR.glob("*.jsonl"), reverse=True):
        name = path.name
        if prefix and not name.startswith(prefix):
            continue
        started = _parse_started(name)
        sid = _extract_session_id(name)
        turns = 0
        updated = None
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        turns += 1
                        if updated is None:
                            try:
                                updated = json.loads(line).get("ts")
                            except Exception:
                                pass
        except Exception:
            continue
        stat = path.stat()
        out.append(
            {
                "file": name,
                "session_id": sid,
                "started_at": started,
                "last_turn_at": updated,
                "turns": turns,
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            }
        )
    return out


def read_session(name: str) -> list[dict[str, Any]]:
    """Read all turn records of one conversation file (name must be a plain *.jsonl filename)."""
    safe = _resolve_name(name)
    if safe is None:
        raise FileNotFoundError(name)
    records: list[dict[str, Any]] = []
    with open(safe, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    return records


def _resolve_name(name: str) -> Path | None:
    if not name or "/" in name or "\\" in name or ".." in name or not name.endswith(".jsonl"):
        return None
    path = (CONVERSATIONS_DIR / name).resolve()
    root = CONVERSATIONS_DIR.resolve()
    if path.parent != root or not path.is_file():
        return None
    return path


def _parse_started(name: str) -> str | None:
    m = re.match(r"^(\d{8})-(\d{6})", name)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        return dt.astimezone().isoformat(timespec="seconds")
    except ValueError:
        return None


def _extract_session_id(name: str) -> str:
    m = re.match(r"^\d{8}-\d{6}(?:-\d+)?_(.+?)\.jsonl$", name)
    return m.group(1) if m else name
