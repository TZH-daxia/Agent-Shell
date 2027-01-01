from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# backend/app/config.py -> backend/ -> agent-shell/
APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
PROJECT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
TASKS_FILE = DATA_DIR / "tasks.json"
LOG_DIR = DATA_DIR / "logs"                    # 日志：app-YYYY-MM-DD.log
CONVERSATIONS_DIR = DATA_DIR / "conversations"  # 对话记录：YYYYMMDD-HHMMSS_<session>.jsonl
DIST_DIR = PROJECT_DIR / "frontend" / "dist"

try:
    from dotenv import load_dotenv

    load_dotenv(BACKEND_DIR / ".env")
except Exception:
    pass


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key, default) or "").strip()


def _int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)) or default)
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_env(key, str(default)) or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """All runtime configuration, loaded once from environment / backend/.env."""

    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "deepseek-chat"))
    # DeepSeek 语音识别：POST /v1/tools/asr
    asr_url: str = field(default_factory=lambda: _env("ASR_URL", "https://api.deepseek.com/v1/tools/asr").rstrip("/"))
    # DeepSeek 网页搜索：POST /v1/tools/search
    search_url: str = field(default_factory=lambda: _env("SEARCH_URL", "https://api.deepseek.com/v1/tools/search").rstrip("/"))
    search_top_k: int = field(default_factory=lambda: _int("SEARCH_TOP_K", 5))
    port: int = field(default_factory=lambda: _int("PORT", 8000))

    # 会话记忆：会话历史默认不截断（0=不限，仅在新对话/刷新页面时清空）；
    # 每次注入模型的短期记忆条数（10 = 5 轮问答）
    history_max_messages: int = field(default_factory=lambda: _int("HISTORY_MAX_MESSAGES", 0))
    history_prompt_messages: int = field(default_factory=lambda: _int("HISTORY_PROMPT_MESSAGES", 10))

    # 调用真实任务接口的超时时间（秒）
    task_timeout_seconds: float = field(default_factory=lambda: _float("TASK_TIMEOUT_SECONDS", 25))

    # 日志级别（DEBUG / INFO / WARNING / ERROR）
    log_level: str = field(default_factory=lambda: (_env("LOG_LEVEL", "INFO") or "INFO").upper())


settings = Settings()
