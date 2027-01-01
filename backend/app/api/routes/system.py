"""系统类接口：健康检查、语音识别。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.config import settings
from app.core import llm
from app.repositories import task_repo

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health() -> dict[str, Any]:
    tasks = task_repo.load_tasks()
    configured = llm.available()
    return {
        "ok": True,
        "llm_configured": configured,
        "model": settings.llm_model if configured else None,
        "task_count": len(tasks),
    }


@router.post("/asr")
async def asr(file: UploadFile = File(...)) -> dict[str, Any]:
    await file.seek(0)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="音频内容为空")
    filename = file.filename or "speech.wav"
    content_type = file.content_type or "audio/wav"
    try:
        return await llm.transcribe(filename, content, content_type)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
