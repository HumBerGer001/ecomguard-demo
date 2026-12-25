import json
import re
import unicodedata
from typing import Any

import fakeredis
import redis

from app.config import DATA_DIR, settings

_client = None


def get_client():
    global _client
    if _client is None:
        if settings.redis_url:
            _client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        else:
            _client = fakeredis.FakeRedis(decode_responses=True)
    return _client


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").strip().lower()
    t = re.sub(r"[\s!！?？。.,，、;；:：~～]+$", "", t)
    t = re.sub(r"\s+", "", t)
    return t


def _load_items() -> list[dict[str, Any]]:
    path = DATA_DIR / "faq.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_faq() -> int:
    items = _load_items()
    client = get_client()
    for item in items:
        payload = json.dumps(
            {
                "answer": item["answer"],
                "source": item.get("source", ""),
                "question": item["question"],
            },
            ensure_ascii=False,
        )
        keys = [item["question"], *item.get("aliases", [])]
        for key in keys:
            client.set(f"faq:{normalize(key)}", payload)
    return len(items)


def lookup(question: str) -> dict[str, Any] | None:
    raw = get_client().get(f"faq:{normalize(question)}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def count() -> int:
    """问答对数量（去重后的 FAQ 条数）。"""
    return len(_load_items())


def key_count() -> int:
    """Redis 里的 key 数量（包含别名 key）。"""
    return len(get_client().keys("faq:*"))


def examples(limit: int = 6) -> list[str]:
    return [item["question"] for item in _load_items()[:limit]]
