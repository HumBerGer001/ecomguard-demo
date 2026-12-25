import uuid
from typing import Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import StateGraph, START, END

from app.samples import APPEAL_CASES

STAGES = ["通知解读", "证据提交", "事实核验", "整改方案", "复核报告"]
REQUIRED_EVIDENCE = {
    "虚假宣传": ["品牌授权书", "质检报告", "整改截图"],
    "描述不符": ["商品实拍图", "质检报告", "沟通记录"],
}
EVIDENCE_HINTS = {
    "品牌授权": "品牌授权书",
    "授权书": "品牌授权书",
    "质检": "质检报告",
    "检测": "质检报告",
    "实拍": "商品实拍图",
    "截图": "整改截图",
    "整改": "整改材料",
    "沟通": "沟通记录",
    "发票": "发票凭证",
    "合同": "合同/进货凭证",
    "证明": "证明材料",
}


class AppealState(TypedDict, total=False):
    appeal_id: str
    case_id: str
    tenant_id: str
    tenant_name: str
    merchant_id: str
    merchant_name: str
    shop_name: str
    violation_type: str
    penalty: str
    rule_basis: str
    description: str
    required_evidence: list
    current_stage: str
    stage_turn_count: int
    total_turn_count: int
    evidence_list: list
    evidence_gaps: list
    history: list
    user_message: str
    bot_reply: str
    report: Optional[dict]
    init: bool


def _find_case(case_id: str) -> dict:
    for case in APPEAL_CASES:
        if case["case_id"] == case_id:
            return case
    return APPEAL_CASES[0]


def load_context_node(state: AppealState) -> dict:
    if state.get("violation_type"):
        return {}
    case = _find_case(state.get("case_id", ""))
    return {
        "case_id": case["case_id"],
        "tenant_id": case.get("tenant_id", ""),
        "tenant_name": case.get("tenant_name", ""),
        "merchant_id": case["merchant_id"],
        "merchant_name": case["merchant_name"],
        "shop_name": case.get("shop_name", ""),
        "violation_type": case["violation_type"],
        "penalty": case["penalty"],
        "rule_basis": case["rule_basis"],
        "description": case["description"],
        "required_evidence": case.get("required_evidence", []),
        "current_stage": state.get("current_stage") or "通知解读",
        "stage_turn_count": int(state.get("stage_turn_count", 0)),
        "total_turn_count": int(state.get("total_turn_count", 0)),
        "evidence_list": list(state.get("evidence_list") or []),
        "evidence_gaps": list(state.get("required_evidence") or case.get("required_evidence", [])),
        "history": list(state.get("history") or []),
    }


def route_after_check(state: AppealState) -> str:
    stage = state.get("current_stage", "通知解读")
    msg = (state.get("user_message") or "").strip()
    if stage == "复核报告" and msg and not state.get("init"):
        return "report"
    return "normal"


def evaluate_evidence_node(state: AppealState) -> dict:
    msg = (state.get("user_message") or "").strip()
    evidence = list(state.get("evidence_list") or [])
    required = list(state.get("required_evidence") or [])
    # 只在「证据提交」阶段解析证据，避免其他阶段的确认语被误当成材料
    if msg and state.get("current_stage") == "证据提交":
        for key, canonical in EVIDENCE_HINTS.items():
            if key == "整改" and "截图" in msg:
                continue
            if key in msg and canonical not in evidence:
                evidence.append(canonical)
        if ("补充" in msg or "说明" in msg) and len(msg) >= 8 and "补充说明" not in evidence:
            evidence.append("补充说明")
    gaps = [item for item in required if item not in evidence]
    return {
        "evidence_list": evidence,
        "evidence_gaps": gaps,
        "total_turn_count": int(state.get("total_turn_count", 0)) + (1 if msg else 0),
    }


def generate_response_node(state: AppealState) -> dict:
    msg = (state.get("user_message") or "").strip()
    init = bool(state.get("init"))
    stage = state.get("current_stage", "通知解读")
    ev = list(state.get("evidence_list") or [])
    gaps = list(state.get("evidence_gaps") or [])
    required = list(state.get("required_evidence") or [])
    violation = state.get("violation_type", "")
    penalty = state.get("penalty", "")
    rule_basis = state.get("rule_basis", "")
    description = state.get("description", "")

    if init:
        reply = (
            f"您好，我是申诉整改助手。您收到的是「{violation}」处罚：{penalty}，依据 {rule_basis}。"
            f"{description} 请先确认您已理解处罚依据，然后进入证据提交阶段。"
        )
        next_stage = stage
    elif stage == "通知解读":
        reply = (
            "已确认。请提交申诉证据，必须材料包括："
            + "、".join(required)
            + "。您可以直接告诉我已提交哪些材料，例如「我已提交品牌授权书和质检报告」。"
        )
        next_stage = "证据提交"
    elif stage == "证据提交":
        if ev:
            gap_text = "、".join(gaps) if gaps else "无"
            reply = f"已收到证据：{'、'.join(ev)}。还缺少：{gap_text}。我将进入事实核验阶段。"
            next_stage = "事实核验"
        else:
            reply = "暂未识别到具体证据，请告诉我已提交的材料，比如「我已提交品牌授权书和质检报告」。"
            next_stage = stage
    elif stage == "事实核验":
        reply = (
            "我已将您提交的证据与原违规记录逐项核对：原始处罚依据为 "
            f"{rule_basis}，证据清单为 {'、'.join(ev) if ev else '暂无'}。"
            "下一步进入整改方案阶段。"
        )
        next_stage = "整改方案"
    elif stage == "整改方案":
        reply = (
            "整改建议：1. 删除违规宣传用语；2. 补充或更新资质证明；3. 按要求提交整改截图。"
            "请回复「同意整改」或直接发送消息，我将进入复核报告阶段。"
        )
        next_stage = "复核报告"
    elif stage == "复核报告":
        reply = "证据已核验完毕，请发送任意消息或点击「生成复核报告」，我将生成申诉复核报告。"
        next_stage = stage
    else:
        reply = "申诉已完成，如需重新发起请选择新的案例。"
        next_stage = stage

    history = list(state.get("history") or [])
    if msg:
        history.append({"role": "user", "content": msg})
    history.append({"role": "assistant", "content": reply})
    return {
        "bot_reply": reply,
        "current_stage": next_stage,
        "stage_turn_count": int(state.get("stage_turn_count", 0)) + (0 if init else 1),
        "history": history,
        "init": False,
    }


def generate_report_node(state: AppealState) -> dict:
    ev = list(state.get("evidence_list") or [])
    gaps = list(state.get("evidence_gaps") or [])
    complete = len(gaps) == 0
    report = {
        "title": "申诉复核报告",
        "case_id": state.get("case_id", ""),
        "merchant_name": state.get("merchant_name", ""),
        "violation_type": state.get("violation_type", ""),
        "rule_basis": state.get("rule_basis", ""),
        "evidence_submitted": ev,
        "evidence_gaps": gaps,
        "evidence_complete": complete,
        "findings": [
            f"原处罚依据：{state.get('rule_basis', '')}",
            f"商家提交证据：{'、'.join(ev) if ev else '无'}",
            f"证据缺口：{'、'.join(gaps) if gaps else '无'}",
        ],
        "recommendation": "证据基本齐全，建议从轻处理或撤销处罚" if complete else "证据仍有缺口，建议维持原处罚，待补充材料后复核",
        "confidence": 0.86 if complete else 0.72,
    }
    report["summary"] = (
        f"{state.get('merchant_name', '')} 的「{state.get('violation_type', '')}」申诉"
        f"已完成复核，{report['recommendation']}。"
    )
    reply = "复核报告已生成：" + report["summary"]
    msg = (state.get("user_message") or "").strip()
    history = list(state.get("history") or [])
    if msg:
        history.append({"role": "user", "content": msg})
    history.append({"role": "assistant", "content": reply})
    return {
        "report": report,
        "bot_reply": reply,
        "current_stage": "已完成",
        "history": history,
        "init": False,
    }


def save_memory_node(state: AppealState) -> dict:
    return {}


def save_report_node(state: AppealState) -> dict:
    return {}


def build_graph():
    builder = StateGraph(AppealState)
    builder.add_node("load_context", load_context_node)
    builder.add_node("check_stage", lambda state: {})
    builder.add_node("evaluate_evidence", evaluate_evidence_node)
    builder.add_node("generate_response", generate_response_node)
    builder.add_node("save_memory", save_memory_node)
    builder.add_node("generate_report", generate_report_node)
    builder.add_node("save_report", save_report_node)
    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "check_stage")
    builder.add_conditional_edges(
        "check_stage",
        route_after_check,
        {"report": "generate_report", "normal": "evaluate_evidence"},
    )
    builder.add_edge("evaluate_evidence", "generate_response")
    builder.add_edge("generate_response", "save_memory")
    builder.add_edge("save_memory", END)
    builder.add_edge("generate_report", "save_report")
    builder.add_edge("save_report", END)
    return builder.compile(checkpointer=MemorySaver())


_graph = build_graph()


def _config(appeal_id: str) -> dict:
    return {"configurable": {"thread_id": f"merchant_demo_appeal_{appeal_id}"}}


def _stage_index(stage: str) -> int:
    if stage in STAGES:
        return STAGES.index(stage)
    return len(STAGES) - 1


def _pack(values: dict) -> dict:
    stage = values.get("current_stage", "通知解读")
    return {
        "appeal_id": values.get("appeal_id", ""),
        "case_id": values.get("case_id", ""),
        "tenant_id": values.get("tenant_id", ""),
        "tenant_name": values.get("tenant_name", ""),
        "merchant_id": values.get("merchant_id", ""),
        "merchant_name": values.get("merchant_name", ""),
        "shop_name": values.get("shop_name", ""),
        "violation_type": values.get("violation_type", ""),
        "penalty": values.get("penalty", ""),
        "rule_basis": values.get("rule_basis", ""),
        "description": values.get("description", ""),
        "stage": stage,
        "stage_index": _stage_index(stage),
        "stage_label": "已完成" if stage == "已完成" else stage,
        "evidence_list": values.get("evidence_list", []),
        "evidence_gaps": values.get("evidence_gaps", []),
        "required_evidence": values.get("required_evidence", []),
        "history": values.get("history", []),
        "reply": values.get("bot_reply", ""),
        "report": values.get("report"),
        "done": stage == "已完成",
    }


async def start_appeal(case_id: str) -> dict:
    appeal_id = "AP-" + uuid.uuid4().hex[:8].upper()
    initial: AppealState = {
        "appeal_id": appeal_id,
        "case_id": case_id,
        "current_stage": "通知解读",
        "stage_turn_count": 0,
        "total_turn_count": 0,
        "evidence_list": [],
        "evidence_gaps": [],
        "history": [],
        "user_message": "",
        "init": True,
    }
    await _graph.ainvoke(initial, config=_config(appeal_id))
    snapshot = await _graph.aget_state(_config(appeal_id))
    values = dict(snapshot.values or {})
    values.setdefault("appeal_id", appeal_id)
    return _pack(values)


async def chat_appeal(appeal_id: str, message: str) -> dict:
    await _graph.ainvoke(
        {"user_message": message, "init": False},
        config=_config(appeal_id),
    )
    snapshot = await _graph.aget_state(_config(appeal_id))
    values = dict(snapshot.values or {})
    values.setdefault("appeal_id", appeal_id)
    return _pack(values)
