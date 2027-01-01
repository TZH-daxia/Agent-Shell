"""排查/检索类接口：历史对话记录与日志文件。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException

from app.config import LOG_DIR
from app.repositories import conversation_repo

router = APIRouter(prefix="/api", tags=["ops"])


@router.get("/conversations")
async def list_conversations(date: str | None = None) -> dict[str, Any]:
    """列出对话记录文件（按时间倒序）。date 可选 YYYY-MM-DD 只过滤当天。"""
    return {"items": conversation_repo.list_sessions(date)}


@router.get("/conversations/{name}")
async def get_conversation(name: str) -> dict[str, Any]:
    """按文件名读取某个会话的全部轮次记录。"""
    try:
        records = conversation_repo.read_session(name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="对话记录不存在")
    return {"file": name, "records": records}


@router.get("/logs")
async def get_logs(date: str | None = None, tail: int = 200) -> dict[str, Any]:
    """查看某一天的应用日志（默认今天，返回末尾 tail 行）。"""
    if date:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise HTTPException(status_code=400, detail="date 格式应为 YYYY-MM-DD")
        day = date
    else:
        day = datetime.now().strftime("%Y-%m-%d")
    path = LOG_DIR / f"app-{day}.log"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{day} 没有日志文件")
    tail = max(1, min(int(tail or 200), 2000))
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return {"date": day, "file": path.name, "total_lines": len(lines), "lines": lines[-tail:]}


@router.get("/logs/dates")
async def list_log_dates() -> dict[str, Any]:
    """列出已有日志的日期。"""
    if not LOG_DIR.exists():
        return {"items": []}
    items = []
    for p in sorted(LOG_DIR.glob("app-*.log"), reverse=True):
        m = re.match(r"^app-(\d{4}-\d{2}-\d{2})\.log$", p.name)
        if m:
            items.append({"date": m.group(1), "file": p.name, "size_bytes": p.stat().st_size})
    return {"items": items}
