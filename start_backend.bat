@echo off
chcp 65001 >nul
title Agent Shell Backend
cd /d "%~dp0backend"
if not exist ".env" (
  echo [提示] 未检测到 backend\.env，将使用规则回退模式（无需 LLM Key 也可体验）。
  echo [提示] 如需接入大模型：复制 .env.example 为 .env 并填写 LLM_API_KEY。
  echo.
)
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
