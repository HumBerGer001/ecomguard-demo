import json
import sqlite3
from datetime import datetime
from typing import Any

from app.config import DATA_DIR, settings


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = _conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS listing_reviews (
                id TEXT PRIMARY KEY,
                title TEXT,
                category TEXT,
                decision TEXT,
                weighted_score REAL,
                result_json TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS qualification_reviews (
                id TEXT PRIMARY KEY,
                merchant_name TEXT,
                category TEXT,
                status TEXT,
                display_json TEXT,
                result_json TEXT,
                reviewer_decision TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS appeals (
                id TEXT PRIMARY KEY,
                case_id TEXT,
                stage TEXT,
                evidence_json TEXT,
                report_json TEXT,
                history_json TEXT,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT,
                action TEXT,
                object_type TEXT,
                object_id TEXT,
                detail TEXT,
                created_at TEXT
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def log_audit(actor: str, action: str, object_type: str, object_id: str, detail: Any = None) -> None:
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO audit_logs (actor, action, object_type, object_id, detail, created_at) VALUES (?,?,?,?,?,?)",
            (actor, action, object_type, object_id, json.dumps(detail, ensure_ascii=False) if detail is not None else None, _now()),
        )
        conn.commit()
    finally:
        conn.close()


def save_listing_review(review_id: str, result: dict) -> None:
    conn = _conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO listing_reviews (id, title, category, decision, weighted_score, result_json, created_at) VALUES (?,?,?,?,?,?,?)",
            (
                review_id,
                result.get("listing", {}).get("title", ""),
                result.get("listing", {}).get("category", ""),
                result.get("decision", ""),
                result.get("weighted_score", 0),
                json.dumps(result, ensure_ascii=False),
                _now(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def save_qualification_review(qualification_id: str, merchant_name: str, category: str, status: str, display: dict) -> None:
    conn = _conn()
    now = _now()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO qualification_reviews (id, merchant_name, category, status, display_json, result_json, reviewer_decision, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (qualification_id, merchant_name, category, status, json.dumps(display, ensure_ascii=False), None, None, now, now),
        )
        conn.commit()
    finally:
        conn.close()


def update_qualification_review(qualification_id: str, status: str, result: dict, reviewer_decision: str | None = None) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE qualification_reviews SET status=?, result_json=?, reviewer_decision=?, updated_at=? WHERE id=?",
            (status, json.dumps(result, ensure_ascii=False), reviewer_decision, _now(), qualification_id),
        )
        conn.commit()
    finally:
        conn.close()


def save_appeal(appeal_id: str, case_id: str, stage: str, evidence: list, report: dict | None, history: list) -> None:
    conn = _conn()
    now = _now()
    try:
        existing = conn.execute("SELECT id FROM appeals WHERE id=?", (appeal_id,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE appeals SET stage=?, evidence_json=?, report_json=?, history_json=?, updated_at=? WHERE id=?",
                (stage, json.dumps(evidence, ensure_ascii=False), json.dumps(report, ensure_ascii=False) if report else None, json.dumps(history, ensure_ascii=False), now, appeal_id),
            )
        else:
            conn.execute(
                "INSERT INTO appeals (id, case_id, stage, evidence_json, report_json, history_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (appeal_id, case_id, stage, json.dumps(evidence, ensure_ascii=False), json.dumps(report, ensure_ascii=False) if report else None, json.dumps(history, ensure_ascii=False), now, now),
            )
        conn.commit()
    finally:
        conn.close()


def overview_counts() -> dict:
    conn = _conn()
    try:
        def count(table: str) -> int:
            try:
                return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except Exception:
                return 0

        return {
            "listing_reviews": count("listing_reviews"),
            "qualification_reviews": count("qualification_reviews"),
            "appeals": count("appeals"),
            "audit_logs": count("audit_logs"),
        }
    finally:
        conn.close()
