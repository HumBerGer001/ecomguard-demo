import uuid
from typing import Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import StateGraph, START, END
from langgraph.types import Command, interrupt

from app.categories import DOC_FLAGS, QUAL_UPLOADS, REQUIRES_DEPOSIT
from app.llm import chat_json


class QualState(TypedDict, total=False):
    qualification_id: str
    merchant_name: str
    category: str
    docs: dict
    track1: dict
    track2: dict
    track3: dict
    issues: list
    summary: str
    risk_level: str
    reviewer_decision: Optional[dict]
    final_decision: str
    final_summary: str


def parse_docs_node(state: QualState) -> dict:
    docs = dict(state.get("docs") or {})
    docs.setdefault("has_business_license", False)
    docs.setdefault("has_food_license", False)
    docs.setdefault("has_brand_auth", False)
    docs.setdefault("has_test_report", False)
    docs.setdefault("has_appraisal_cert", False)
    docs.setdefault("deposit_paid", False)
    docs.setdefault("license_expired", False)
    docs.setdefault("auth_company_name", "")
    docs.setdefault("brand_name", "")
    docs.setdefault("auth_brand_name", "")
    docs.setdefault("file_issues", [])
    docs.setdefault("files", {})
    return {"docs": docs}


async def three_tracks_node(state: QualState) -> dict:
    merchant_name = str(state.get("merchant_name", "")).strip()
    category = str(state.get("category", "")).strip()
    docs = state.get("docs") or {}

    # 轨道一：上传文件校验 + 规则校验
    required_uploads = QUAL_UPLOADS.get(category, ["营业执照"])
    t1_items = []
    for label in required_uploads:
        flag = DOC_FLAGS.get(label, "")
        ok = bool(docs.get(flag)) if flag else False
        t1_items.append({
            "name": f"{label}（上传文件）",
            "status": "pass" if ok else "fail",
            "detail": "已上传并通过基础校验" if ok else f"缺少{label}，或文件未通过校验",
        })
    if REQUIRES_DEPOSIT.get(category):
        ok = bool(docs.get("deposit_paid"))
        t1_items.append({
            "name": "保证金门槛（结构化校验）",
            "status": "pass" if ok else "fail",
            "detail": "保证金已缴纳并达到门槛" if ok else "保证金未缴纳或未达到类目门槛",
        })
    if docs.get("license_expired"):
        t1_items.append({"name": "证件有效期", "status": "fail", "detail": "证件已过期，无法通过资质审核"})
    else:
        t1_items.append({"name": "证件有效期", "status": "pass", "detail": "证件在有效期内"})
    for issue in docs.get("file_issues") or []:
        if isinstance(issue, dict):
            t1_items.append({
                "name": f"{issue.get('doc', '文件')} 文件校验",
                "status": "fail",
                "detail": issue.get("reason", "文件不合规"),
            })
    track1 = {
        "name": "轨道一 · 文件/规则校验",
        "status": "pass" if all(i["status"] == "pass" for i in t1_items) else "fail",
        "items": t1_items,
    }

    # 轨道二：LLM 语义核验（mock 为确定性判断，接入 DeepSeek 时由模型补充说明）
    auth_company = str(docs.get("auth_company_name", "")).strip()
    brand_name = str(docs.get("brand_name", "")).strip()
    auth_brand = str(docs.get("auth_brand_name", "")).strip()
    t2_items = []
    if auth_company:
        ok = auth_company == merchant_name
        t2_items.append({
            "name": "主体名称一致性",
            "status": "pass" if ok else "fail",
            "detail": "营业执照与授权书主体一致" if ok else f"授权书主体「{auth_company}」与商家「{merchant_name}」不一致",
        })
    else:
        t2_items.append({"name": "主体名称一致性", "status": "pass", "detail": "未提供授权书，按类目要求判断"})
    if brand_name or auth_brand:
        ok = brand_name == auth_brand
        t2_items.append({
            "name": "品牌名称一致性",
            "status": "pass" if ok else "fail",
            "detail": "品牌名称一致" if ok else f"品牌「{brand_name}」与授权品牌「{auth_brand}」不一致",
        })
    else:
        t2_items.append({"name": "品牌名称一致性", "status": "pass", "detail": "不适用（未提供品牌信息）"})
    mock_t2 = {"items": t2_items, "note": "LLM 语义核验完成：核查了主体、品牌与授权关系。"}
    system = (
        "你是电商商家资质审核员。根据商家主体、类目、授权书和证件信息做语义核验，"
        "输出 JSON：{\"items\": [{\"name\":\"...\",\"status\":\"pass|fail\",\"detail\":\"...\"}], \"note\":\"...\"}。"
        "不要编造未提供的信息。"
    )
    user = f"商家：{merchant_name}；类目：{category}；授权书主体：{auth_company or '无'}；品牌：{brand_name or '无'}；授权品牌：{auth_brand or '无'}"
    llm_t2 = await chat_json(system, user, mock_t2)
    # 判定结果以确定性的字段比对为准，LLM 只补充语义核验说明，避免模型误判影响 Demo 稳定性
    t2_note = mock_t2["note"]
    if isinstance(llm_t2, dict) and isinstance(llm_t2.get("note"), str) and llm_t2["note"].strip():
        t2_note = llm_t2["note"].strip()
    track2 = {
        "name": "轨道二 · LLM 语义核验",
        "status": "pass" if all(i.get("status") == "pass" for i in t2_items) else "fail",
        "items": t2_items,
        "note": t2_note,
    }

    # 轨道三：跨文档一致性
    t3_items = []
    if auth_company and auth_company != merchant_name:
        t3_items.append({"name": "主体名称冲突", "status": "fail", "detail": f"营业执照：{merchant_name}；授权书：{auth_company}"})
    if brand_name and auth_brand and brand_name != auth_brand:
        t3_items.append({"name": "品牌名称冲突", "status": "fail", "detail": f"商品品牌：{brand_name}；授权品牌：{auth_brand}"})
    if docs.get("license_expired"):
        t3_items.append({"name": "证件有效期冲突", "status": "fail", "detail": "证件已过期，无法作为有效资质"})
    if not t3_items:
        t3_items.append({"name": "跨文档一致性", "status": "pass", "detail": "未发现跨文档冲突"})
    track3 = {
        "name": "轨道三 · 跨文档一致性",
        "status": "pass" if all(i["status"] == "pass" for i in t3_items) else "fail",
        "items": t3_items,
    }

    issues = []
    for track in (track1, track2, track3):
        for item in track["items"]:
            if item.get("status") == "fail":
                issues.append({
                    "track": track["name"],
                    "name": item.get("name", ""),
                    "detail": item.get("detail", ""),
                })
    return {"track1": track1, "track2": track2, "track3": track3, "issues": issues}


def aggregate_node(state: QualState) -> dict:
    issues = state.get("issues") or []
    risk_level = "high" if issues else "low"
    summary = (
        f"资质三轨初筛完成：共发现 {len(issues)} 项异常，请修正后重新提交。"
        if issues
        else "资质三轨初筛完成：三轨均通过，未发现冲突或缺失，提交审核员确认。"
    )
    return {"summary": summary, "risk_level": risk_level}


async def reviewer_review_node(state: QualState) -> dict:
    display = {
        "qualification_id": state.get("qualification_id", ""),
        "merchant_name": state.get("merchant_name", ""),
        "category": state.get("category", ""),
        "track1": state.get("track1", {}),
        "track2": state.get("track2", {}),
        "track3": state.get("track3", {}),
        "issues": state.get("issues", []),
        "summary": state.get("summary", ""),
        "risk_level": state.get("risk_level", "low"),
        "docs": state.get("docs", {}),
        "message": "请审核员确认资质审核结果",
    }
    decision = interrupt(display)
    return {"reviewer_decision": decision}


def apply_decision_node(state: QualState) -> dict:
    decision = state.get("reviewer_decision") or {}
    action = decision.get("action", "approve") if isinstance(decision, dict) else "approve"
    comment = decision.get("comment", "") if isinstance(decision, dict) else ""
    final_decision = "approved" if action == "approve" else "rejected"
    base = state.get("summary", "")
    final_summary = (
        f"审核员已确认通过。{base}"
        if final_decision == "approved"
        else f"审核员已驳回。{base}"
    )
    if comment:
        final_summary += f" 审核意见：{comment}"
    return {"final_decision": final_decision, "final_summary": final_summary}


def build_graph():
    builder = StateGraph(QualState)
    builder.add_node("parse_docs", parse_docs_node)
    builder.add_node("three_tracks", three_tracks_node)
    builder.add_node("aggregate", aggregate_node)
    builder.add_node("reviewer_review", reviewer_review_node)
    builder.add_node("apply_decision", apply_decision_node)
    builder.add_edge(START, "parse_docs")
    builder.add_edge("parse_docs", "three_tracks")
    builder.add_edge("three_tracks", "aggregate")
    builder.add_edge("aggregate", "reviewer_review")
    builder.add_edge("reviewer_review", "apply_decision")
    builder.add_edge("apply_decision", END)
    return builder.compile(checkpointer=MemorySaver())


_graph = build_graph()


def _thread_id(qualification_id: str) -> str:
    return f"merchant_demo_qualification_{qualification_id}"


def _config(qualification_id: str) -> dict:
    return {"configurable": {"thread_id": _thread_id(qualification_id)}}


def _display_from_values(values: dict) -> dict:
    return {
        "qualification_id": values.get("qualification_id", ""),
        "merchant_name": values.get("merchant_name", ""),
        "category": values.get("category", ""),
        "track1": values.get("track1", {}),
        "track2": values.get("track2", {}),
        "track3": values.get("track3", {}),
        "issues": values.get("issues", []),
        "summary": values.get("summary", ""),
        "risk_level": values.get("risk_level", "low"),
        "docs": values.get("docs", {}),
        "message": "请审核员确认资质审核结果",
    }


async def precheck_qualification(payload: dict) -> dict:
    """只做 AI 初筛，不进入 interrupt / 审核员队列。"""
    state: QualState = {
        "qualification_id": payload.get("qualification_id", "PRE"),
        "merchant_name": payload.get("merchant_name", ""),
        "category": payload.get("category", ""),
        "docs": payload.get("docs", {}),
    }
    parsed = parse_docs_node(state)
    state.update(parsed)
    tracks = await three_tracks_node(state)
    state.update(tracks)
    agg = aggregate_node(state)
    state.update(agg)
    return {
        "passed": not bool(state.get("issues")),
        "display": _display_from_values(dict(state)),
    }


async def submit_qualification(payload: dict, qualification_id: str | None = None) -> dict:
    qualification_id = qualification_id or ("QR-" + uuid.uuid4().hex[:8].upper())
    initial: QualState = {
        "qualification_id": qualification_id,
        "merchant_name": payload.get("merchant_name", ""),
        "category": payload.get("category", ""),
        "docs": payload.get("docs", {}),
    }
    await _graph.ainvoke(initial, config=_config(qualification_id))
    snapshot = await _graph.aget_state(_config(qualification_id))
    values = dict(snapshot.values or {})
    return {
        "qualification_id": qualification_id,
        "status": "pending_review",
        "display": _display_from_values(values),
    }


async def confirm_qualification(qualification_id: str, action: str, comment: str = "") -> dict:
    decision = {"action": action, "comment": comment}
    await _graph.ainvoke(Command(resume=decision), config=_config(qualification_id))
    snapshot = await _graph.aget_state(_config(qualification_id))
    values = dict(snapshot.values or {})
    return {
        "qualification_id": qualification_id,
        "status": values.get("final_decision", "rejected"),
        "final_decision": values.get("final_decision", "rejected"),
        "final_summary": values.get("final_summary", ""),
        "reviewer_decision": values.get("reviewer_decision"),
        "display": _display_from_values(values),
    }
