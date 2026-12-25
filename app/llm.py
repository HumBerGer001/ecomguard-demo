import json
import logging
import re
from typing import Any

from openai import AsyncOpenAI

from app.config import settings

logger = logging.getLogger("ecomguard.llm")

_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=30.0,
        )
    return _client


def _extract_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(text[start:end + 1])
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


async def chat_text(
    system: str,
    user: str,
    mock: str,
    temperature: float = 0.3,
    max_tokens: int = 800,
) -> str:
    """调用 DeepSeek 文本回答；无 Key / 调用失败时返回 mock。"""
    if not settings.api_ready:
        return mock
    try:
        resp = await _get_client().chat.completions.create(
            model=settings.deepseek_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        content = resp.choices[0].message.content or ""
        return content.strip() or mock
    except Exception as exc:
        logger.warning("DeepSeek chat_text failed, fallback to mock: %s", exc)
        return mock


async def chat_json(
    system: str,
    user: str,
    mock: dict[str, Any],
    temperature: float = 0.0,
    max_tokens: int = 1200,
) -> dict[str, Any]:
    """调用 DeepSeek 返回 JSON；无 Key / 调用失败 / 解析失败时返回 mock。"""
    if not settings.api_ready:
        return mock
    try:
        kwargs = dict(
            model=settings.deepseek_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        try:
            resp = await _get_client().chat.completions.create(
                response_format={"type": "json_object"},
                **kwargs,
            )
        except Exception:
            resp = await _get_client().chat.completions.create(**kwargs)
        content = resp.choices[0].message.content or ""
        parsed = _extract_json(content)
        if parsed is None:
            logger.warning("DeepSeek chat_json returned non-JSON, fallback to mock")
            return mock
        return parsed
    except Exception as exc:
        logger.warning("DeepSeek chat_json failed, fallback to mock: %s", exc)
        return mock
