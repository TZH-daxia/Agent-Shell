"""把一次 /api/chat 的 SSE 事件流整理成一条可落盘的对话记录。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any


class TurnRecorder:
    """Feeds on raw SSE frames produced by `agent.run` and builds the turn record."""

    def __init__(self, session_id: str, user_message: str, task_id_hint: str | None = None) -> None:
        self.session_id = session_id
        self.user_message = user_message
        self.task_id_hint = task_id_hint
        self.started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self.reply_text = ""
        self.steps: list[dict[str, str]] = []
        self.state: dict[str, Any] | None = None
        self.active_state: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None
        self.options: list[dict[str, str]] = []
        self.sources: list[dict[str, Any]] = []
        self.error: str | None = None
        self._buffer = ""

    def feed(self, chunk: str) -> None:
        self._buffer += chunk
        while True:
            idx = self._buffer.find("\n\n")
            if idx < 0:
                break
            frame = self._buffer[:idx]
            self._buffer = self._buffer[idx + 2 :]
            self._handle_frame(frame)

    def _handle_frame(self, frame: str) -> None:
        event = "message"
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines:
            return
        try:
            data = json.loads("\n".join(data_lines))
        except Exception:
            return

        if event == "token":
            self.reply_text += str(data.get("text") or "")
        elif event == "step":
            stage = data.get("stage") or ""
            step_key = data.get("step_key") or ""
            existing = next(
                (s for s in self.steps if s.get("stage") == stage and (s.get("step_key") or "") == step_key),
                None,
            )
            payload = {"stage": stage, "status": data.get("status", ""), "label": data.get("label", "")}
            if step_key:
                payload["step_key"] = step_key
            if existing is not None:
                existing.update(payload)
            else:
                self.steps.append(payload)
        elif event == "state":
            self.state = data
            if data.get("task"):
                self.active_state = data
        elif event == "result":
            self.result = data
        elif event == "options":
            self.options = data if isinstance(data, list) else []
        elif event == "sources":
            self.sources = data if isinstance(data, list) else []
        elif event == "error":
            self.error = str(data.get("message") or "")

    def finish(self, duration_ms: int) -> "TurnRecorder":
        self.duration_ms = duration_ms
        return self

    def to_record(self) -> dict[str, Any]:
        final_state = self.state or {}
        active = self.active_state or {}  # last state that still carried a task (before the post-execution reset)
        task = active.get("task") or final_state.get("task") or None
        slots = dict(active.get("slots") or {})
        if self.result and isinstance(self.result.get("slots"), dict):
            slots.update(self.result["slots"])
        missing = [m.get("label") for m in (active.get("missing") or final_state.get("missing") or [])]
        return {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "duration_ms": getattr(self, "duration_ms", None),
            "user_message": self.user_message,
            "task_id_hint": self.task_id_hint,
            "assistant_reply": self.reply_text,
            "task": task,
            "slots": slots,
            "missing": missing,
            "final_phase": final_state.get("phase"),
            "steps": self.steps,
            "result": self.result,
            "options": self.options,
            "sources": self.sources,
            "error": self.error,
        }
