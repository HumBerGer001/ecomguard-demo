"""Redis 持久化的 Demo 业务状态。

数据保存在 Redis（默认 fakeredis）的单个 key `ecomguard:state` 中，
同时写一份 JSON 备份到 data/state_backup.json，保证刷新页面 / 重启进程后数据不丢。
"""
import json
import uuid
from datetime import datetime
from typing import Any

from app import faq
from app.categories import CATEGORY_NAMES
from app.config import DATA_DIR

STATE_KEY = "ecomguard:state"
BACKUP_PATH = DATA_DIR / "state_backup.json"

DEFAULT_TENANTS = [
    {
        "id": "T001",
        "name": "华东文玩拍卖平台",
        "merchants": [
            {"id": "M-10086", "name": "云南茗品商贸有限公司", "shop_name": "茗品滋补旗舰店"},
            {"id": "M-10231", "name": "瑞丽翡翠原石商行", "shop_name": "瑞丽翡翠原石"},
            {"id": "M-10305", "name": "上海奢品汇贸易有限公司", "shop_name": "奢品汇二手奢品"},
        ],
    },
    {
        "id": "T002",
        "name": "华南艺术品拍卖平台",
        "merchants": [
            {"id": "M-20001", "name": "广州雅集斋文化有限公司", "shop_name": "雅集斋文玩"},
            {"id": "M-20002", "name": "深圳琥珀工坊贸易有限公司", "shop_name": "琥珀工坊"},
            {"id": "M-20003", "name": "厦门紫砂堂艺术品有限公司", "shop_name": "紫砂堂"},
        ],
    },
    {
        "id": "T003",
        "name": "北方文玩拍卖平台",
        "merchants": [
            {"id": "M-30001", "name": "北京翰墨轩文化有限公司", "shop_name": "翰墨轩书画"},
            {"id": "M-30002", "name": "天津津门钱币社", "shop_name": "津门钱币"},
            {"id": "M-30003", "name": "沈阳玉石汇商贸有限公司", "shop_name": "玉石汇"},
        ],
    },
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def default_state() -> dict[str, Any]:
    # 演示商家 M-10086 预先通过全类目资质，方便直接演示拍品审查；
    # 其他商家需要先提交资质审核并由审核员确认通过后，才能发布拍品。
    approved = [
        {
            "tenant_id": "T001",
            "merchant_id": "M-10086",
            "merchant_name": "云南茗品商贸有限公司",
            "category": c,
            "qualification_id": "SEED-APPROVED",
            "approved_at": now(),
        }
        for c in CATEGORY_NAMES
    ]
    return {
        "tenants": DEFAULT_TENANTS,
        "sessions": {},
        "approved_qualifications": approved,
        "governance_pipelines": {},
        "qualification_submissions": {},
        "listing_reviews": {},
        "appeals": {},
    }


def _client():
    return faq.get_client()


def save_state(state: dict[str, Any]) -> None:
    raw = json.dumps(state, ensure_ascii=False)
    _client().set(STATE_KEY, raw)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_PATH.write_text(raw, encoding="utf-8")


def get_state() -> dict[str, Any]:
    raw = _client().get(STATE_KEY)
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            pass
    if BACKUP_PATH.exists():
        try:
            state = json.loads(BACKUP_PATH.read_text(encoding="utf-8"))
            _client().set(STATE_KEY, json.dumps(state, ensure_ascii=False))
            return state
        except Exception:
            pass
    state = default_state()
    save_state(state)
    return state


def load_store() -> dict[str, Any]:
    return get_state()


def find_tenant(state: dict, tenant_id: str) -> dict | None:
    for t in state.get("tenants", []):
        if t["id"] == tenant_id:
            return t
    return None


def find_merchant(state: dict, tenant_id: str, merchant_id: str) -> dict | None:
    tenant = find_tenant(state, tenant_id)
    if not tenant:
        return None
    for m in tenant.get("merchants", []):
        if m["id"] == merchant_id:
            return m
    return None


def create_session(profile: dict) -> str:
    state = get_state()
    sid = "S-" + uuid.uuid4().hex[:16]
    state.setdefault("sessions", {})[sid] = profile
    save_state(state)
    return sid


def get_session(sid: str) -> dict | None:
    if not sid:
        return None
    state = get_state()
    return (state.get("sessions") or {}).get(sid)


def delete_session(sid: str) -> None:
    state = get_state()
    if sid and sid in state.get("sessions", {}):
        del state["sessions"][sid]
        save_state(state)


def is_approved(state: dict, tenant_id: str, merchant_id: str, category: str) -> bool:
    for item in state.get("approved_qualifications", []):
        if (
            item.get("tenant_id") == tenant_id
            and item.get("merchant_id") == merchant_id
            and item.get("category") == category
        ):
            return True
    return False


def add_approved(state: dict, tenant_id: str, merchant_id: str, merchant_name: str, category: str, qualification_id: str) -> None:
    if is_approved(state, tenant_id, merchant_id, category):
        return
    state.setdefault("approved_qualifications", []).append({
        "tenant_id": tenant_id,
        "merchant_id": merchant_id,
        "merchant_name": merchant_name,
        "category": category,
        "qualification_id": qualification_id,
        "approved_at": now(),
    })


def tenant_tree(state: dict) -> list[dict]:
    return state.get("tenants", [])
