"""LLM / ASR 客户端：OpenAI 兼容的 Chat Completions + DeepSeek 语音识别。"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncGenerator

import httpx

from app.config import settings
from app.core.logging import get_logger

log = get_logger("llm")


def available() -> bool:
    return bool(settings.llm_api_key and settings.llm_base_url and settings.llm_model)


def search_available() -> bool:
    return bool(settings.llm_api_key and settings.search_url)


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }


def _parse_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


async def chat_json(system: str, user: str, timeout: float = 40.0) -> dict[str, Any] | None:
    """Request a JSON object from the LLM. Returns None when unavailable or failed."""
    if not available():
        return None
    payload: dict[str, Any] = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "stream": False,
    }
    http_timeout = httpx.Timeout(connect=8.0, read=timeout, write=timeout, pool=timeout)
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                resp = await client.post(
                    f"{settings.llm_base_url}/chat/completions",
                    headers=_headers(),
                    json={**payload, "response_format": {"type": "json_object"}},
                )
                if resp.status_code >= 400:
                    resp = await client.post(
                        f"{settings.llm_base_url}/chat/completions", headers=_headers(), json=payload
                    )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                parsed = _parse_json(content)
                if parsed is None:
                    log.warning("chat_json returned non-JSON content: %r", content[:200])
                return parsed
        except (httpx.NetworkError, httpx.TimeoutException) as exc:
            log.warning("chat_json network error (attempt %d/3): %s: %s", attempt + 1, type(exc).__name__, exc)
            if attempt < 2:
                await asyncio.sleep(0.6 * (attempt + 1))
        except Exception as exc:
            log.warning("chat_json failed: %s: %s", type(exc).__name__, exc)
            return None
    return None


async def chat_stream(messages: list[dict[str, str]], timeout: float = 90.0) -> AsyncGenerator[str, None]:
    """Stream content deltas from the LLM. Yields nothing on failure."""
    if not available():
        return
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": 0.3,
        "stream": True,
    }
    http_timeout = httpx.Timeout(connect=8.0, read=timeout, write=timeout, pool=timeout)
    for attempt in range(3):
        emitted = False
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                async with client.stream(
                    "POST", f"{settings.llm_base_url}/chat/completions", headers=_headers(), json=payload
                ) as resp:
                    if resp.status_code >= 400:
                        log.warning("chat_stream http %s (attempt %d/3)", resp.status_code, attempt + 1)
                        if resp.status_code >= 500 and attempt < 2:
                            await asyncio.sleep(0.6 * (attempt + 1))
                            continue
                        return
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            return
                        try:
                            data = json.loads(chunk)
                            delta = data["choices"][0].get("delta", {}).get("content") or ""
                            if delta:
                                emitted = True
                                yield delta
                        except Exception:
                            continue
            return
        except (httpx.NetworkError, httpx.TimeoutException) as exc:
            log.warning("chat_stream network error (attempt %d/3): %s: %s", attempt + 1, type(exc).__name__, exc)
            if emitted or attempt == 2:
                return
            await asyncio.sleep(0.6 * (attempt + 1))
        except Exception as exc:
            log.warning("chat_stream failed: %s: %s", type(exc).__name__, exc)
            return


async def transcribe(
    filename: str, content: bytes, content_type: str = "audio/wav", timeout: float = 120.0
) -> dict[str, Any]:
    """Send an audio file to DeepSeek ASR (POST /v1/tools/asr).

    Accepts 16-bit PCM WAV or Ogg Opus, <= 8 MiB, <= 120s. Returns {"text", "duration_ms"};
    raises RuntimeError with a user-facing message on failure.
    """
    if not settings.llm_api_key or not settings.asr_url:
        raise RuntimeError("未配置语音识别服务（LLM_API_KEY / ASR_URL）")
    if len(content) > 8 * 1024 * 1024:
        raise RuntimeError("音频文件超过 8 MiB 限制")
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                settings.asr_url,
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                files={"file": (filename, content, content_type)},
            )
    except httpx.TimeoutException:
        log.warning("asr timeout")
        raise RuntimeError("语音识别超时，请重试")
    except httpx.NetworkError as exc:
        log.warning(
            "asr connect failed url=%s: %s: %s",
            settings.asr_url,
            type(exc).__name__,
            exc,
        )
        raise RuntimeError("无法连接语音识别服务（上游网络异常或代理不可用），请检查网络后重试")
    except Exception as exc:
        log.warning("asr request failed: %s: %s", type(exc).__name__, exc)
        raise RuntimeError(f"语音识别请求失败：{type(exc).__name__}: {exc}")

    if resp.status_code >= 400:
        detail = ""
        try:
            body = resp.json()
            detail = body.get("error", {}).get("message") or body.get("message") or body.get("detail") or ""
        except Exception:
            detail = (resp.text or "")[:200]
        hints = {
            400: "音频格式不支持，需为 16 位 PCM WAV 或 Ogg Opus",
            408: "音频上传超时",
            413: "音频文件过大（上限 8 MiB）",
            429: "语音识别请求过于频繁，请稍后再试",
            503: "语音识别服务繁忙，请稍后再试",
            504: "语音识别超时，请重试",
        }
        msg = hints.get(resp.status_code) or f"语音识别失败（HTTP {resp.status_code}）"
        log.warning("asr http %s: %s", resp.status_code, detail[:200])
        raise RuntimeError(f"{msg}：{detail}" if detail else msg)

    data = resp.json()
    return {"text": str(data.get("text") or "").strip(), "duration_ms": data.get("duration_ms")}


async def web_search(
    query: str,
    *,
    ori_question: str | None = None,
    count: int | None = None,
    timeout: float = 40.0,
) -> list[dict[str, Any]]:
    """Query DeepSeek Web Search (POST /v1/tools/search). Returns normalized result items; raises RuntimeError."""
    if not search_available():
        raise RuntimeError("未配置联网搜索服务（LLM_API_KEY / SEARCH_URL）")
    top_k = max(1, min(int(count or settings.search_top_k), 50))
    payload: dict[str, Any] = {"query": (query or "").strip()[:1000], "count": top_k}
    if ori_question:
        payload["ori_question"] = ori_question[:1000]
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                settings.search_url,
                headers={
                    "Authorization": f"Bearer {settings.llm_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.TimeoutException:
        log.warning("web_search timeout: query=%r", query[:80])
        raise RuntimeError("联网搜索超时")
    except Exception as exc:
        log.warning("web_search failed: %s: %s", type(exc).__name__, exc)
        raise RuntimeError(f"联网搜索请求失败：{type(exc).__name__}: {exc}")

    if resp.status_code >= 400:
        detail = ""
        try:
            body = resp.json()
            detail = body.get("error", {}).get("message") or body.get("message") or body.get("detail") or ""
        except Exception:
            detail = (resp.text or "")[:200]
        log.warning("web_search http %s: %s", resp.status_code, detail[:200])
        raise RuntimeError(f"联网搜索失败（HTTP {resp.status_code}）" + (f"：{detail}" if detail else ""))

    try:
        items = resp.json().get("results") or []
    except Exception:
        raise RuntimeError("联网搜索返回格式异常")

    results: list[dict[str, Any]] = []
    for it in items[:top_k]:
        if not isinstance(it, dict):
            continue
        results.append(
            {
                "title": str(it.get("title") or "").strip(),
                "url": str(it.get("url") or "").strip(),
                "snippet": str(it.get("snippet") or "").strip(),
                "summary": str(it.get("summary") or "").strip()[:1000],
                "site_name": it.get("site_name"),
                "date": it.get("date"),
            }
        )
    return results
