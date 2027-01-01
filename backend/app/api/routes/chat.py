"""对话相关接口：SSE 对话入口与会话重置。

每轮对话结束后由 TurnRecorder 把完整过程写入对话存储层（conversations/*.jsonl）。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.schemas import ChatRequest
from app.core.logging import get_logger
from app.repositories import conversation_repo, session_repo
from app.services import agent
from app.services.turn_recorder import TurnRecorder

router = APIRouter(prefix="/api", tags=["chat"])
log = get_logger("chat")


@router.post("/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    async def gen():
        started = time.perf_counter()
        recorder = TurnRecorder(req.session_id, req.message, req.task_id)
        try:
            async for chunk in agent.run(req.session_id, req.message, req.task_id):
                recorder.feed(chunk)
                yield chunk
        except Exception as exc:  # keep the stream well-formed even on bugs
            message = f"服务异常：{type(exc).__name__}: {exc}"
            recorder.error = message
            log.exception("session=%s unhandled error", req.session_id)
            yield agent.ev("error", {"message": message})
            yield agent.ev("done", {})
        finally:
            duration_ms = int((time.perf_counter() - started) * 1000)
            recorder.finish(duration_ms)
            try:
                path = conversation_repo.append_turn(req.session_id, recorder.to_record())
                log.info(
                    "session=%s saved turn -> %s (%dms)",
                    req.session_id,
                    path.name,
                    duration_ms,
                )
            except Exception:
                log.exception("session=%s failed to save conversation turn", req.session_id)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/session/reset")
async def reset_session(req: ChatRequest) -> dict[str, Any]:
    session_repo.reset_session(req.session_id)
    conversation_repo.end_session(req.session_id)
    return {"ok": True}
