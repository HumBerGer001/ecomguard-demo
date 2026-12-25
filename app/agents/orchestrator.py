"""Orchestrator：四类治理业务统一入口。

职责：
1. 统一 AgentRequest / AgentResponse 契约；
2. 规则前置拦截五类社交/元问题（零 Token）；
3. LLM 六标签意图路由：policy_qa / listing_review / qualification_audit / appeal / multi_agent / clarify；
4. 单 Agent 直达 + 「资质审核 → 拍品审查」Pipeline 串联；
5. Pipeline 在资质审核 interrupt 处挂起，审核员确认后自动续跑拍品审查。
"""
import re
import uuid
from typing import Optional

from pydantic import BaseModel, Field

from app import db, store
from app.agents import listing_review as listing_agent
from app.agents import policy_qa as qa_agent
from app.agents import qualification_audit as qual_agent
from app.categories import CATEGORY_NAMES, CATEGORY_RULE_BY_NAME, DOC_FLAGS
from app.llm import chat_json
from app.samples import APPEAL_CASES, QUALIFICATION_SAMPLES

INTENTS = {
    "policy_qa": "规则问答",
    "listing_review": "拍品发布审查",
    "qualification_audit": "商家资质审核",
    "appeal": "违规申诉",
    "multi_agent": "Pipeline 串联",
    "clarify": "需求澄清",
}

PIPELINE_STATUS_LABELS = {
    "waiting_reviewer": "等待审核员确认",
    "waiting_listing": "资质已通过 · 待上传拍品",
    "completed": "已完成",
    "stopped": "已中止",
    "needs_input": "待提交资质",
    "precheck_failed": "资质初筛未通过 · 待修改",
}


def _extract_category_from_text(text: str) -> str:
    q = text or ""
    for name in sorted(CATEGORY_NAMES, key=len, reverse=True):
        if name in q:
            return name
    return ""


class AgentRequest(BaseModel):
    """统一请求契约。"""
    query: str = ""
    intent_hint: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    context: dict = Field(default_factory=dict)


class AgentResponse(BaseModel):
    """统一响应契约。"""
    request_id: str
    route: str
    route_label: str
    mode: str
    confidence: float
    reason: str
    reply: str
    result: dict = Field(default_factory=dict)
    trace: list = Field(default_factory=list)
    action: Optional[dict] = None
    pipeline: Optional[dict] = None


# ================= 规则前置拦截（五类社交/元问题，零 Token） =================
_GREETINGS = ("你好", "您好", "hi", "hello", "嗨", "哈喽", "在吗", "早上好", "下午好", "晚上好")
_THANKS = ("谢谢", "感谢", "多谢", "thanks", "thankyou", "thank")
_BYES = ("再见", "拜拜", "bye", "下次见", "晚安", "回头见")
_IDENTITY_RE = re.compile(r"(你是谁|你叫什么|你是什么|介绍一下你自己|你是机器人|能介绍一下你自己|你是什么ai|你是什么模型)")
_FEATURE_RE = re.compile(r"(你有什么功能|你能做什么|你可以做什么|怎么用|怎么使用|使用说明|能帮我做什么|你可以帮我做什么)")


def _normalize_social(text: str) -> str:
    s = (text or "").strip().lower()
    return re.sub(r"[\s。！？!?.,，~～…、]+", "", s)


def rule_pre_intercept(query: str) -> Optional[dict]:
    """只拦截纯社交/元问题，避免吞掉混合的业务问题（如「你好，我想问...」）。"""
    plain = _normalize_social(query)
    if not plain:
        return None
    core = plain
    stripped_greeting = False
    for g in sorted(_GREETINGS, key=len, reverse=True):
        if core.startswith(g):
            core = core[len(g):]
            stripped_greeting = True
            break
    core = re.sub(r"[呀啊呢吧嘛哦]+$", "", core)
    if core in _THANKS or (len(plain) <= 8 and any(t in plain for t in _THANKS) and not core):
        return {"category": "感谢", "reply": "不客气，很高兴为您服务。如还有资质、拍品审查或申诉方面的问题，随时告诉我。"}
    if core in _BYES:
        return {"category": "道别", "reply": "再见，祝您经营顺利！有治理需求随时回到统一入口。"}
    if not core and stripped_greeting:
        return {"category": "问候", "reply": "您好！我是 EcomGuard 统一治理入口的智能助手，可以帮您处理规则问答、拍品审核、商家资质审核和违规申诉。请直接告诉我您的诉求。"}
    if _IDENTITY_RE.fullmatch(core):
        return {
            "category": "身份询问",
            "reply": "我是 EcomGuard 平台治理 Orchestrator，负责把您的诉求路由到规则问答、拍品审查、商家资质审核、违规申诉四个 Agent，并支持「资质审核 → 拍品审查」Pipeline 串联。",
        }
    if _FEATURE_RE.fullmatch(core):
        return {
            "category": "功能询问",
            "reply": "我可以处理四类治理业务：1）规则问答；2）拍品发布审查；3）商家资质审核；4）违规申诉。也可以识别复合诉求，自动编排「资质审核 → 拍品审查」串联流程。",
        }
    if plain in _THANKS:
        return {"category": "感谢", "reply": "不客气，很高兴为您服务。如还有资质、拍品审查或申诉方面的问题，随时告诉我。"}
    return None


# ================= 意图路由 =================
def _keyword_route(query: str, payload: dict) -> dict:
    q = (query or "").lower()
    has_payload_pipeline = bool(payload.get("listing")) and (
        bool(payload.get("qualification")) or payload.get("pipeline")
    )
    if has_payload_pipeline or any(k in q for k in ("串联", "pipeline", "资质审核→拍品审查", "资质审核->拍品审查", "资质审核 -> 拍品审查")):
        return {"intent": "multi_agent", "confidence": 0.93, "reason": "同时涉及资质审核与拍品审查，需要 Pipeline 串联"}
    asking = any(k in q for k in ("需要什么", "什么要求", "有哪些", "规则", "怎么", "如何", "多少", "标准", "条件", "多久", "吗", "？", "?"))
    requesting = any(k in q for k in ("帮我", "我要", "我想", "提交", "申请", "开始", "执行", "办理", "发起"))
    if asking and not requesting:
        return {"intent": "policy_qa", "confidence": 0.9, "reason": "用户在询问平台规则/准入要求，属于知识型问答"}
    has_qual = any(k in q for k in ("资质", "入驻", "准入", "营业执照", "许可证"))
    has_listing = any(k in q for k in ("拍品", "上架", "发布", "审查", "标题", "商品"))
    if has_qual and has_listing and any(k in q for k in ("发布", "上架", "审查", "并", "再", "串联")):
        return {"intent": "multi_agent", "confidence": 0.9, "reason": "用户希望先完成资质审核再发布拍品，编排 Pipeline 串联"}
    if any(k in q for k in ("申诉", "违规处罚", "处罚", "扣分", "撤销", "整改", "举证", "保证金处罚")):
        return {"intent": "appeal", "confidence": 0.9, "reason": "用户诉求涉及违规处罚与申诉"}
    if has_qual:
        return {"intent": "qualification_audit", "confidence": 0.86, "reason": "用户要办理/提交商家资质审核"}
    if has_listing:
        return {"intent": "listing_review", "confidence": 0.86, "reason": "用户要发布或审查拍品"}
    return {"intent": "clarify", "confidence": 0.62, "reason": "输入与四类治理业务不明确相关，需要澄清"}


async def _route_intent(req: AgentRequest) -> dict:
    if req.intent_hint and req.intent_hint in INTENTS:
        return {
            "intent": req.intent_hint,
            "confidence": 1.0,
            "reason": "业务入口显式指定意图（单 Agent 直达 / Pipeline）",
            "source": "explicit",
        }
    rule = _keyword_route(req.query, req.payload)
    if not (req.query or "").strip() and req.payload:
        return {**rule, "source": "rule"}
    payload_keys = list((req.payload or {}).keys())
    system = (
        "你是文玩拍卖电商合规平台的 Orchestrator 意图路由器。只能从以下六个标签中选择一个：\n"
        "- policy_qa：询问平台规则、资质要求、类目准入、处罚标准、流程等知识型问题；\n"
        "- listing_review：要求审查/发布/上架某个拍品（没有同时要求先办资质）；\n"
        "- qualification_audit：要求提交/申请/办理/审核商家资质、入驻某类目（没有同时要求发布拍品）；\n"
        "- appeal：要求对违规处罚发起申诉、提交证据、撤销处罚、整改；\n"
        "- multi_agent：明确同时需要资质审核和拍品审查/发布（Pipeline 串联），如“入驻并发布拍品”；\n"
        "- clarify：与治理业务无关，或信息不足无法判断。\n"
        "关键区分：问“需要什么资质/有什么要求”属于 policy_qa；说“帮我提交资质/我要入驻”属于 qualification_audit。\n"
        "只输出 JSON：{\"intent\":\"...\",\"confidence\":0到1的小数,\"reason\":\"一句话理由\"}。"
    )
    user = f"用户输入：{req.query}\n附加信息键：{payload_keys}"
    mock = {"intent": rule["intent"], "confidence": rule["confidence"], "reason": rule["reason"]}
    result = await chat_json(system, user, mock)
    intent = str((result or {}).get("intent") or "").strip()
    if intent not in INTENTS:
        intent = rule["intent"]
    try:
        confidence = float((result or {}).get("confidence", rule["confidence"]))
    except Exception:
        confidence = rule["confidence"]
    confidence = max(0.0, min(1.0, confidence))
    reason = str((result or {}).get("reason") or rule["reason"]).strip() or rule["reason"]
    return {"intent": intent, "confidence": round(confidence, 2), "reason": reason, "source": "llm"}


# ================= 资质 / 拍品公共执行 =================
def _build_qual_payload(session: dict, qual_payload: dict) -> dict:
    qual_payload = qual_payload or {}
    sample_id = qual_payload.get("sample_id")
    sample = next((s for s in QUALIFICATION_SAMPLES if s["id"] == sample_id), None)
    category = str(qual_payload.get("category") or (sample or {}).get("category") or "").strip()
    if sample:
        docs = dict(sample.get("docs") or {})
        merchant_name = session["merchant_name"]
        # 样例中的授权主体若与样例商家一致，视为当前商家的自洽样例
        if docs.get("auth_company_name") and docs.get("auth_company_name") == sample.get("merchant_name"):
            docs["auth_company_name"] = merchant_name
        uploaded_labels = list(qual_payload.get("uploaded_docs") or sample.get("uploaded_docs") or [])
        files_meta: dict = {}
        for label in uploaded_labels:
            if label in DOC_FLAGS:
                docs[DOC_FLAGS[label]] = True
                files_meta[label] = {
                    "doc": label,
                    "name": f"{label}_样例.pdf",
                    "size": 262144,
                    "content_type": "application/pdf",
                    "path": "",
                    "sample": True,
                }
    else:
        docs = dict(qual_payload.get("docs") or {})
        merchant_name = str(qual_payload.get("merchant_name") or session["merchant_name"]).strip()
        uploaded_labels = list(qual_payload.get("uploaded_labels") or [])
        files_meta = dict(qual_payload.get("files") or {})
        for label in uploaded_labels:
            if label in DOC_FLAGS and label not in files_meta:
                files_meta[label] = {
                    "doc": label,
                    "name": f"{label}_样例.pdf",
                    "size": 262144,
                    "content_type": "application/pdf",
                    "path": "",
                    "sample": True,
                }
                docs[DOC_FLAGS[label]] = True
    defaults = {
        "has_business_license": False,
        "has_food_license": False,
        "has_brand_auth": False,
        "has_test_report": False,
        "has_appraisal_cert": False,
        "deposit_paid": False,
        "license_expired": False,
        "auth_company_name": "",
        "brand_name": "",
        "auth_brand_name": "",
    }
    for k, v in defaults.items():
        docs.setdefault(k, v)
    docs["file_issues"] = list(docs.get("file_issues") or [])
    docs["files"] = files_meta
    return {
        "merchant_name": merchant_name,
        "category": category,
        "docs": docs,
        "files": files_meta,
        "uploaded_labels": uploaded_labels,
    }


async def _submit_qualification(session: dict, qual_payload: dict, source: str = "orchestrator") -> dict:
    built = _build_qual_payload(session, qual_payload)
    category = built["category"]
    if category not in CATEGORY_RULE_BY_NAME:
        return {"status": "invalid", "message": f"未知类目或缺少类目：{category or '空'}"}
    qid = "QR-" + uuid.uuid4().hex[:8].upper()
    payload = {
        "qualification_id": qid,
        "merchant_name": built["merchant_name"],
        "category": category,
        "docs": built["docs"],
    }
    pre = await qual_agent.precheck_qualification(payload)
    display = pre["display"]
    meta_info = {
        "tenant_id": session["tenant_id"],
        "tenant_name": session["tenant_name"],
        "merchant_id": session["merchant_id"],
        "merchant_name": session["merchant_name"],
        "shop_name": session["shop_name"],
        "submitted_at": store.now(),
        "files": built["files"],
        "uploaded_labels": built["uploaded_labels"],
        "source": source,
    }
    display.update(meta_info)
    state = store.get_state()
    if not pre["passed"]:
        issues = display.get("issues", [])
        record = {
            "qualification_id": qid,
            "status": "precheck_failed",
            "category": category,
            "display": display,
            "issues": issues,
            "summary": display.get("summary", ""),
            "reviewer_decision": None,
            **meta_info,
        }
        state.setdefault("qualification_submissions", {})[qid] = record
        store.save_state(state)
        db.log_audit(session.get("display_name", "商家"), "Pipeline/入口提交资质（AI初筛未通过）", "qualification", qid, {"source": source, "issues": len(issues)})
        return {
            "status": "precheck_failed",
            "qualification_id": qid,
            "category": category,
            "display": display,
            "issues": issues,
            "summary": display.get("summary", ""),
            "files": built["files"],
            "uploaded_labels": built["uploaded_labels"],
        }
    result = await qual_agent.submit_qualification(payload, qualification_id=qid)
    graph_display = result["display"]
    graph_display.update(meta_info)
    state = store.get_state()
    record = {
        "qualification_id": qid,
        "status": "pending_review",
        "category": category,
        "display": graph_display,
        "issues": graph_display.get("issues", []),
        "summary": graph_display.get("summary", ""),
        "reviewer_decision": None,
        **meta_info,
    }
    state.setdefault("qualification_submissions", {})[qid] = record
    store.save_state(state)
    db.log_audit(session.get("display_name", "商家"), "Pipeline/入口提交资质（AI初筛通过）", "qualification", qid, {"source": source, "category": category})
    return {
        "status": "pending_review",
        "qualification_id": qid,
        "category": category,
        "display": graph_display,
        "issues": [],
        "summary": graph_display.get("summary", ""),
        "files": built["files"],
        "uploaded_labels": built["uploaded_labels"],
    }


async def _run_listing_review(session_like: dict, listing: dict, source: str = "orchestrator", pipeline_id: Optional[str] = None) -> dict:
    category = str(listing.get("category") or "").strip()
    state = store.get_state()
    if not store.is_approved(state, session_like["tenant_id"], session_like["merchant_id"], category):
        return {
            "status": "blocked",
            "category": category,
            "message": f"类目「{category or '未知'}」尚未通过资质审核，请先完成该类目资质审核并由审核员确认通过",
        }
    result = await listing_agent.review_listing(listing)
    result.update({
        "tenant_id": session_like["tenant_id"],
        "tenant_name": session_like.get("tenant_name", ""),
        "merchant_id": session_like["merchant_id"],
        "merchant_name": session_like.get("merchant_name", ""),
        "shop_name": session_like.get("shop_name", ""),
        "submitted_at": store.now(),
        "source": source,
    })
    if pipeline_id:
        result["pipeline_id"] = pipeline_id
    low_score = result["weighted_score"] < 80 or result["decision"] in ("manual", "reject")
    result["review_status"] = "pending_reviewer" if low_score else "auto_done"
    result["reviewer_decision"] = None
    state = store.get_state()
    state.setdefault("listing_reviews", {})[result["review_id"]] = result
    store.save_state(state)
    db.log_audit(session_like.get("display_name") or session_like.get("merchant_name") or "商家", "提交拍品审查", "listing", result["review_id"], {
        "source": source,
        "decision": result["decision"],
        "score": result["weighted_score"],
        "pipeline_id": pipeline_id,
    })
    return {"status": "reviewed", "result": result}


# ================= Pipeline：资质审核 → 拍品审查 =================
def _public_pipeline(p: dict) -> dict:
    return {k: v for k, v in p.items() if k != "listing_payload"}


def _stage2_pending(summary: str = "待资质审核通过后自动执行") -> dict:
    return {
        "name": "拍品审查",
        "agent": "listing_review",
        "status": "pending",
        "status_label": "待执行",
        "summary": summary,
    }


async def _run_pipeline(session: dict, req: AgentRequest, request_id: str) -> tuple[dict, str, Optional[dict]]:
    payload = req.payload or {}
    listing = payload.get("listing") or {}
    qual_payload = dict(payload.get("qualification") or {})
    category = str(qual_payload.get("category") or listing.get("category") or "").strip()
    if not category:
        category = _extract_category_from_text(req.query)
    pid = "PL-" + uuid.uuid4().hex[:8].upper()
    now = store.now()
    pipeline = {
        "pipeline_id": pid,
        "request_id": request_id,
        "tenant_id": session["tenant_id"],
        "tenant_name": session.get("tenant_name", ""),
        "merchant_id": session["merchant_id"],
        "merchant_name": session.get("merchant_name", ""),
        "shop_name": session.get("shop_name", ""),
        "category": category,
        "status": "needs_input",
        "status_label": PIPELINE_STATUS_LABELS["needs_input"],
        "stage1": {},
        "stage2": _stage2_pending(),
        "listing_payload": listing,
        "trace": [],
        "created_at": now,
        "updated_at": now,
    }

    if not listing:
        stage1_summary = (
            f"请先提交类目「{category}」的商家资质材料；AI 初筛不通过会立即提示原因，初筛通过后进入审核员确认。"
            if category
            else "请先前往资质审核页选择类目并提交商家资质材料；AI 初筛不通过会立即提示原因，初筛通过后进入审核员确认。"
        )
        pipeline["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "needs_input",
            "status_label": "待提交资质",
            "qualification_id": "",
            "summary": stage1_summary,
            "issues": [],
            "reused": False,
        }
        pipeline["stage2"] = {
            "name": "拍品审查",
            "agent": "listing_review",
            "status": "pending",
            "status_label": "待上传拍品",
            "summary": "资质审核确认通过后，继续上传拍品并执行拍品审查。",
        }
        pipeline["status"] = "needs_input"
        pipeline["status_label"] = PIPELINE_STATUS_LABELS["needs_input"]
        pipeline["summary"] = (
            f"已创建 Pipeline 计划（{category or '待选类目'}）：资质审核 → 拍品审查。"
            "请先提交资质审核；审核员确认通过后，可直接继续上传拍品并执行拍品审查。"
        )
        pipeline["trace"].append({"node": "pipeline", "status": "plan", "detail": f"生成持久化 Pipeline 计划：资质审核 → 拍品审查（{category or '待选类目'}）"})
        state = store.get_state()
        state.setdefault("governance_pipelines", {})[pid] = pipeline
        store.save_state(state)
        reply = (
            "已创建 Pipeline 计划「资质审核 → 拍品审查」"
            + (f"，类目：{category}。" if category else "。")
            + "请点击下方按钮前往资质审核提交材料：AI 初筛不通过会立即提示原因；初筛通过并经审核员确认后，"
            "回到统一入口或资质页点击「继续下一步：拍品审查」上传拍品即可。"
        )
        return _public_pipeline(pipeline), reply, {
            "type": "navigate",
            "view": "qualification",
            "label": "前往提交资质",
            "pipeline_id": pid,
            "category": category,
        }

    if not category or category not in CATEGORY_RULE_BY_NAME:
        pipeline["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "failed",
            "status_label": "缺少有效类目",
            "qualification_id": "",
            "summary": f"类目「{category or '空'}」不在平台 15 个类目范围内，Pipeline 中止。",
            "issues": [{"name": "类目校验", "detail": "无效类目"}],
            "reused": False,
        }
        pipeline["stage2"] = {"name": "拍品审查", "agent": "listing_review", "status": "skipped", "status_label": "未执行", "summary": "类目无效，未进入拍品审查。"}
        pipeline["status"] = "stopped"
        pipeline["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
        pipeline["summary"] = "类目校验失败，Pipeline 已中止。"
        pipeline["trace"].append({"node": "pipeline", "status": "failed", "detail": "类目校验失败，Pipeline 中止"})
        state = store.get_state()
        state.setdefault("governance_pipelines", {})[pid] = pipeline
        store.save_state(state)
        return _public_pipeline(pipeline), pipeline["summary"], {"type": "navigate", "view": "qualification", "label": "前往资质审核"}

    state = store.get_state()
    approved = next((
        x for x in state.get("approved_qualifications", [])
        if x.get("tenant_id") == session["tenant_id"] and x.get("merchant_id") == session["merchant_id"] and x.get("category") == category
    ), None)

    if approved:
        pipeline["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "reused",
            "status_label": "已通过（复用已获批资质）",
            "qualification_id": approved.get("qualification_id", ""),
            "summary": f"类目「{category}」已具备有效资质，无需重复审核，直接进入拍品审查。",
            "issues": [],
            "reused": True,
        }
        pipeline["trace"].append({"node": "pipeline", "status": "pass", "detail": f"资质审核：复用已获批资质（{approved.get('qualification_id', '')}）"})
    else:
        qres = await _submit_qualification(session, {**qual_payload, "category": category}, source="pipeline")
        if qres["status"] == "invalid":
            pipeline["stage1"] = {
                "name": "资质审核",
                "agent": "qualification_audit",
                "status": "failed",
                "status_label": "资料无效",
                "qualification_id": "",
                "summary": qres.get("message", "资质资料无效"),
                "issues": [{"name": "资质资料", "detail": qres.get("message", "资质资料无效")}],
                "reused": False,
            }
            pipeline["stage2"] = {"name": "拍品审查", "agent": "listing_review", "status": "skipped", "status_label": "未执行", "summary": "资质资料无效，Pipeline 已中止。"}
            pipeline["status"] = "stopped"
            pipeline["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
            pipeline["summary"] = "资质资料无效，Pipeline 已中止。"
            pipeline["trace"].append({"node": "pipeline", "status": "failed", "detail": "资质资料无效，Pipeline 中止"})
            state = store.get_state()
            state.setdefault("governance_pipelines", {})[pid] = pipeline
            store.save_state(state)
            return _public_pipeline(pipeline), pipeline["summary"], {"type": "navigate", "view": "qualification", "label": "前往资质审核"}
        if qres["status"] == "precheck_failed":
            pipeline["stage1"] = {
                "name": "资质审核",
                "agent": "qualification_audit",
                "status": "failed",
                "status_label": "AI 初筛未通过",
                "qualification_id": qres["qualification_id"],
                "summary": qres.get("summary", "资质 AI 初筛未通过"),
                "issues": qres.get("issues", []),
                "reused": False,
            }
            pipeline["stage2"] = {"name": "拍品审查", "agent": "listing_review", "status": "skipped", "status_label": "未执行", "summary": "资质审核初筛未通过，Pipeline 已在第一步中止，未进入拍品审查。"}
            pipeline["status"] = "stopped"
            pipeline["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
            pipeline["summary"] = f"资质审核 AI 初筛未通过（{len(qres.get('issues', []))} 项异常），Pipeline 已中止，未进入拍品审查。"
            pipeline["trace"].append({"node": "pipeline", "status": "failed", "detail": f"资质 AI 初筛未通过（{len(qres.get('issues', []))} 项异常），Pipeline 中止"})
            state = store.get_state()
            state.setdefault("governance_pipelines", {})[pid] = pipeline
            store.save_state(state)
            return _public_pipeline(pipeline), pipeline["summary"], {"type": "navigate", "view": "qualification", "label": "前往资质审核"}
        # 初筛通过，等待审核员确认；保存 listing_payload 以便审核员确认后自动续跑
        pipeline["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "pending_review",
            "status_label": "AI 初筛通过 · 等待审核员确认",
            "qualification_id": qres["qualification_id"],
            "summary": qres.get("summary", "资质三轨初筛通过，已提交审核员确认。"),
            "issues": [],
            "reused": False,
        }
        pipeline["stage2"] = {
            "name": "拍品审查",
            "agent": "listing_review",
            "status": "pending",
            "status_label": "等待资质审核通过",
            "summary": "审核员确认资质通过后，Orchestrator 将自动继续执行拍品审查。",
        }
        pipeline["status"] = "waiting_reviewer"
        pipeline["status_label"] = PIPELINE_STATUS_LABELS["waiting_reviewer"]
        pipeline["summary"] = "资质审核 AI 初筛已通过，已提交审核员确认（interrupt 暂停）；审核员确认通过后 Pipeline 会自动续跑拍品审查。"
        pipeline["trace"].append({"node": "qualification_audit", "status": "pending_review", "detail": f"资质 {qres['qualification_id']} 通过 AI 初筛，interrupt 等待审核员确认"})
        state = store.get_state()
        state.setdefault("governance_pipelines", {})[pid] = pipeline
        store.save_state(state)
        return _public_pipeline(pipeline), "Pipeline 第一步完成：资质审核 AI 初筛已通过，已提交审核员确认。审核员确认通过后，系统会自动继续执行拍品审查，无需重新发起。", {"type": "navigate", "view": "mine", "label": "查看我的记录"}

    # ---- 第二步：拍品审查 ----
    session_like = {
        "tenant_id": session["tenant_id"],
        "tenant_name": session.get("tenant_name", ""),
        "merchant_id": session["merchant_id"],
        "merchant_name": session.get("merchant_name", ""),
        "shop_name": session.get("shop_name", ""),
        "display_name": session.get("display_name") or session.get("merchant_name") or "商家",
    }
    pipeline["trace"].append({"node": "listing_review", "status": "running", "detail": "资质审核已通过，开始执行拍品审查"})
    res = await _run_listing_review(session_like, listing, source="pipeline", pipeline_id=pid)
    if res["status"] == "blocked":
        pipeline["stage2"] = {
            "name": "拍品审查",
            "agent": "listing_review",
            "status": "blocked",
            "status_label": "被拦截",
            "summary": res.get("message", "拍品审查被拦截"),
        }
        pipeline["status"] = "stopped"
        pipeline["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
        pipeline["summary"] = f"资质审核已完成，但拍品审查被拦截：{res.get('message', '')}"
        pipeline["trace"].append({"node": "pipeline", "status": "failed", "detail": "拍品审查被拦截，Pipeline 中止"})
        state = store.get_state()
        state.setdefault("governance_pipelines", {})[pid] = pipeline
        store.save_state(state)
        return _public_pipeline(pipeline), pipeline["summary"], {"type": "navigate", "view": "listing", "label": "前往拍品审查"}
    rec = res["result"]
    low = rec["review_status"] == "pending_reviewer"
    pipeline["stage2"] = {
        "name": "拍品审查",
        "agent": "listing_review",
        "status": "completed",
        "status_label": "审查完成",
        "review_id": rec["review_id"],
        "weighted_score": rec["weighted_score"],
        "decision": rec["decision"],
        "decision_label": rec["decision_label"],
        "review_status": rec["review_status"],
        "issues_count": len(rec.get("issues", [])),
        "summary": rec.get("summary", ""),
    }
    pipeline["listing_review_id"] = rec["review_id"]
    pipeline["status"] = "completed"
    pipeline["status_label"] = PIPELINE_STATUS_LABELS["completed"]
    pipeline["summary"] = (
        f"Pipeline 执行完成：资质审核{'复用已获批资质' if pipeline['stage1'].get('reused') else '已通过'} → "
        f"拍品审查加权得分 {rec['weighted_score']} 分，结论「{rec['decision_label']}」"
        + ("，已进入审核员低分复核队列。" if low else "，AI 自动通过。")
    )
    pipeline["trace"].append({"node": "listing_review", "status": "completed", "detail": f"拍品审查完成：加权 {rec['weighted_score']} 分，结论 {rec['decision_label']}"})
    state = store.get_state()
    state.setdefault("governance_pipelines", {})[pid] = pipeline
    store.save_state(state)
    reply = (
        f"Pipeline 执行完成：资质审核{'复用已获批资质' if pipeline['stage1'].get('reused') else '已通过'} → "
        f"拍品审查得分 {rec['weighted_score']}（结论：{rec['decision_label']}），"
        + ("已进入审核员低分复核队列，可在审核员端继续复核。" if low else "AI 自动通过，可正常发布。")
    )
    return _public_pipeline(pipeline), reply, {"type": "navigate", "view": "mine", "label": "查看我的记录"}


def attach_qualification_to_pipeline(
    pipeline_id: str,
    tenant_id: str,
    merchant_id: str,
    category: str,
    qualification_id: str,
    status: str,
    summary: str,
    issues: Optional[list] = None,
) -> Optional[dict]:
    """把商家在资质页提交的资质审核关联到统一入口创建的 Pipeline 计划。"""
    if not pipeline_id:
        return None
    state = store.get_state()
    p = (state.get("governance_pipelines") or {}).get(pipeline_id)
    if not p or p.get("tenant_id") != tenant_id or p.get("merchant_id") != merchant_id:
        return None
    if p.get("status") == "completed":
        return _public_pipeline(p)
    issues = issues or []
    category = category or p.get("category") or ""
    p["category"] = category
    p["updated_at"] = store.now()
    p.setdefault("trace", [])
    if status == "precheck_failed":
        p["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "failed",
            "status_label": "AI 初筛未通过",
            "qualification_id": qualification_id,
            "summary": summary or "资质 AI 初筛未通过",
            "issues": issues,
            "reused": False,
        }
        p["stage2"] = {
            "name": "拍品审查",
            "agent": "listing_review",
            "status": "pending",
            "status_label": "待资质审核通过",
            "summary": "请修改资质材料并重新提交；通过后继续上传拍品并执行拍品审查。",
        }
        p["status"] = "precheck_failed"
        p["status_label"] = PIPELINE_STATUS_LABELS["precheck_failed"]
        p["summary"] = f"资质审核 AI 初筛未通过（{len(issues)} 项异常），请修改后重新提交；Pipeline 暂未进入下一步。"
        p["trace"].append({"node": "qualification_audit", "status": "failed", "detail": f"资质 {qualification_id} AI 初筛未通过（{len(issues)} 项异常），待商家修改重提"})
    elif status == "pending_review":
        p["stage1"] = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "pending_review",
            "status_label": "AI 初筛通过 · 等待审核员确认",
            "qualification_id": qualification_id,
            "summary": summary or "资质三轨初筛通过，已提交审核员确认。",
            "issues": [],
            "reused": False,
        }
        p["stage2"] = {
            "name": "拍品审查",
            "agent": "listing_review",
            "status": "pending",
            "status_label": "待资质审核通过",
            "summary": "审核员确认通过后，继续上传拍品并执行拍品审查。",
        }
        p["status"] = "waiting_reviewer"
        p["status_label"] = PIPELINE_STATUS_LABELS["waiting_reviewer"]
        p["summary"] = "资质审核 AI 初筛已通过，已提交审核员确认（interrupt 暂停）；审核员确认通过后，请继续下一步：上传拍品并执行拍品审查。"
        p["trace"].append({"node": "qualification_audit", "status": "pending_review", "detail": f"资质 {qualification_id} 通过 AI 初筛，interrupt 等待审核员确认"})
    else:
        return _public_pipeline(p)
    state["governance_pipelines"][pipeline_id] = p
    store.save_state(state)
    return _public_pipeline(p)


def attach_listing_to_pipeline(
    pipeline_id: str,
    tenant_id: str,
    merchant_id: str,
    category: str,
    result: dict,
) -> Optional[dict]:
    """把商家在拍品审查页提交的拍品与 Pipeline 第二步关联并完成 Pipeline。"""
    if not pipeline_id:
        return None
    state = store.get_state()
    p = (state.get("governance_pipelines") or {}).get(pipeline_id)
    if not p or p.get("tenant_id") != tenant_id or p.get("merchant_id") != merchant_id:
        return None
    category = category or p.get("category") or ""
    if p.get("category") and category and p.get("category") != category:
        return None
    p["category"] = category
    stage1 = dict(p.get("stage1") or {})
    if stage1.get("status") not in ("approved", "reused"):
        stage1 = {
            "name": "资质审核",
            "agent": "qualification_audit",
            "status": "approved",
            "status_label": "审核员已确认通过",
            "qualification_id": stage1.get("qualification_id", ""),
            "summary": f"类目「{category}」资质已通过，Pipeline 继续执行拍品审查。",
            "issues": [],
            "reused": False,
        }
    p["stage1"] = stage1
    low = result.get("review_status") == "pending_reviewer"
    p["stage2"] = {
        "name": "拍品审查",
        "agent": "listing_review",
        "status": "completed",
        "status_label": "审查完成",
        "review_id": result.get("review_id", ""),
        "weighted_score": result.get("weighted_score"),
        "decision": result.get("decision", ""),
        "decision_label": result.get("decision_label", ""),
        "review_status": result.get("review_status", ""),
        "issues_count": len(result.get("issues", [])),
        "summary": result.get("summary", ""),
    }
    p["listing_review_id"] = result.get("review_id", "")
    p["status"] = "completed"
    p["status_label"] = PIPELINE_STATUS_LABELS["completed"]
    p["updated_at"] = store.now()
    p["summary"] = (
        f"Pipeline 执行完成：资质审核已通过 → 拍品审查加权得分 {result.get('weighted_score')} 分，结论「{result.get('decision_label')}」"
        + ("，已进入审核员低分复核队列。" if low else "，AI 自动通过。")
    )
    p.setdefault("trace", []).append({
        "node": "listing_review",
        "status": "completed",
        "detail": f"拍品审查完成：加权 {result.get('weighted_score')} 分，结论 {result.get('decision_label')}",
    })
    state["governance_pipelines"][pipeline_id] = p
    store.save_state(state)
    return _public_pipeline(p)


async def resume_pipelines_for_qualification(qualification_id: str, final_decision: str, comment: str = "") -> list[dict]:
    """审核员确认/驳回资质后，自动续跑等待中的 Pipeline。"""
    state = store.get_state()
    pipelines = state.get("governance_pipelines") or {}
    targets = [
        pid for pid, p in pipelines.items()
        if p.get("status") == "waiting_reviewer" and (p.get("stage1") or {}).get("qualification_id") == qualification_id
    ]
    resumed: list[dict] = []
    for pid in targets:
        p = pipelines[pid]
        if final_decision != "approved":
            p["stage1"]["status"] = "rejected"
            p["stage1"]["status_label"] = "审核员已驳回"
            p["stage1"]["summary"] = f"审核员已驳回类目「{p.get('category')}」资质申请，Pipeline 已中止，拍品审查未执行。"
            if comment:
                p["stage1"]["summary"] += f" 审核意见：{comment}"
            p["stage2"] = {"name": "拍品审查", "agent": "listing_review", "status": "skipped", "status_label": "未执行", "summary": "资质审核未通过，拍品审查不会执行。"}
            p["status"] = "stopped"
            p["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
            p["summary"] = "资质审核被审核员驳回，Pipeline 已中止，拍品审查未执行。"
            p["updated_at"] = store.now()
            p.setdefault("trace", []).append({"node": "pipeline", "status": "stopped", "detail": "资质审核被驳回，Pipeline 中止"})
            store.save_state(state)
            resumed.append(_public_pipeline(p))
            continue
        # 审核员确认通过：自动继续拍品审查
        session_like = {
            "tenant_id": p["tenant_id"],
            "tenant_name": p.get("tenant_name", ""),
            "merchant_id": p["merchant_id"],
            "merchant_name": p.get("merchant_name", ""),
            "shop_name": p.get("shop_name", ""),
            "display_name": p.get("shop_name") or p.get("merchant_name") or "商家",
        }
        listing = p.get("listing_payload") or {}
        if not listing:
            # 自然语言发起的 Pipeline：资质通过后不强制跳转，等待商家点击「继续下一步：拍品审查」上传拍品
            state2 = store.get_state()
            p2 = (state2.get("governance_pipelines") or {}).get(pid)
            if not p2:
                continue
            p2["stage1"]["status"] = "approved"
            p2["stage1"]["status_label"] = "审核员已确认通过"
            p2["stage1"]["summary"] = f"审核员已确认通过类目「{p2.get('category')}」资质。"
            if comment:
                p2["stage1"]["summary"] += f" 审核意见：{comment}"
            p2["stage2"] = {
                "name": "拍品审查",
                "agent": "listing_review",
                "status": "waiting_listing",
                "status_label": "待上传拍品",
                "summary": "资质审核已确认通过，请继续下一步：上传拍品并执行拍品审查。",
            }
            p2["status"] = "waiting_listing"
            p2["status_label"] = PIPELINE_STATUS_LABELS["waiting_listing"]
            p2["updated_at"] = store.now()
            p2["summary"] = "资质审核已确认通过，Pipeline 等待商家继续下一步：上传拍品并执行拍品审查。"
            p2.setdefault("trace", []).append({"node": "pipeline", "status": "waiting_listing", "detail": "资质审核确认通过，等待商家继续拍品审查"})
            store.save_state(state2)
            resumed.append(_public_pipeline(p2))
            continue
        res = await _run_listing_review(session_like, listing, source="pipeline", pipeline_id=pid)
        state2 = store.get_state()
        p2 = (state2.get("governance_pipelines") or {}).get(pid)
        if not p2:
            continue
        p2["stage1"]["status"] = "approved"
        p2["stage1"]["status_label"] = "审核员已确认通过"
        p2["stage1"]["summary"] = f"审核员已确认通过类目「{p2.get('category')}」资质，Pipeline 自动续跑拍品审查。"
        if comment:
            p2["stage1"]["summary"] += f" 审核意见：{comment}"
        if res["status"] == "reviewed":
            rec = res["result"]
            low = rec["review_status"] == "pending_reviewer"
            p2["stage2"] = {
                "name": "拍品审查",
                "agent": "listing_review",
                "status": "completed",
                "status_label": "审查完成",
                "review_id": rec["review_id"],
                "weighted_score": rec["weighted_score"],
                "decision": rec["decision"],
                "decision_label": rec["decision_label"],
                "review_status": rec["review_status"],
                "issues_count": len(rec.get("issues", [])),
                "summary": rec.get("summary", ""),
            }
            p2["listing_review_id"] = rec["review_id"]
            p2["status"] = "completed"
            p2["status_label"] = PIPELINE_STATUS_LABELS["completed"]
            p2["summary"] = (
                f"资质审核确认通过，Pipeline 自动续跑拍品审查完成：加权得分 {rec['weighted_score']} 分，结论「{rec['decision_label']}」"
                + ("，已转审核员复核。" if low else "，AI 自动通过。")
            )
            p2["updated_at"] = store.now()
            p2.setdefault("trace", []).append({"node": "pipeline", "status": "completed", "detail": "资质审核确认通过，自动续跑拍品审查完成"})
        else:
            p2["stage2"] = {"name": "拍品审查", "agent": "listing_review", "status": "blocked", "status_label": "被拦截", "summary": res.get("message", "")}
            p2["status"] = "stopped"
            p2["status_label"] = PIPELINE_STATUS_LABELS["stopped"]
            p2["updated_at"] = store.now()
            p2["summary"] = f"资质审核已通过，但拍品审查被拦截：{res.get('message', '')}"
            p2.setdefault("trace", []).append({"node": "pipeline", "status": "stopped", "detail": "拍品审查被拦截，Pipeline 中止"})
        store.save_state(state2)
        resumed.append(_public_pipeline(p2))
    return resumed


# ================= 单 Agent 直达 =================
async def _direct_listing(session: dict, listing: dict) -> tuple[dict, str, Optional[dict]]:
    res = await _run_listing_review(session, listing, source="orchestrator")
    if res["status"] == "blocked":
        return res, res["message"] + "。请先完成该类目资质审核，或使用「资质审核 → 拍品审查」Pipeline 串联。", {"type": "navigate", "view": "qualification", "label": "前往资质审核"}
    rec = res["result"]
    low = rec["review_status"] == "pending_reviewer"
    reply = (
        f"拍品审查完成：{rec['listing'].get('title', '')}，六维加权得分 {rec['weighted_score']} 分，结论「{rec['decision_label']}」，"
        f"发现 {len(rec.get('issues', []))} 项问题。"
        + ("已进入审核员低分复核队列。" if low else "AI 自动通过，可正常发布。")
    )
    return res, reply, {"type": "navigate", "view": "mine", "label": "查看我的记录"}


async def _direct_qualification(session: dict, qual_payload: dict) -> tuple[dict, str, Optional[dict]]:
    state = store.get_state()
    category = str((qual_payload or {}).get("category") or "")
    sample_id = (qual_payload or {}).get("sample_id")
    if not category and sample_id:
        sample = next((s for s in QUALIFICATION_SAMPLES if s["id"] == sample_id), None)
        category = (sample or {}).get("category", "")
    if category and store.is_approved(state, session["tenant_id"], session["merchant_id"], category):
        approved = next((
            x for x in state.get("approved_qualifications", [])
            if x.get("tenant_id") == session["tenant_id"] and x.get("merchant_id") == session["merchant_id"] and x.get("category") == category
        ), {})
        res = {"status": "reused", "category": category, "qualification_id": approved.get("qualification_id", ""), "message": f"类目「{category}」已通过资质审核，无需重复提交。"}
        return res, res["message"], {"type": "navigate", "view": "listing", "label": "前往拍品审查"}
    res = await _submit_qualification(session, qual_payload, source="orchestrator")
    if res["status"] == "precheck_failed":
        reply = f"资质审核 AI 初筛未通过，共发现 {len(res.get('issues', []))} 项异常，未进入审核员队列。请修正后重新提交。"
        return res, reply, {"type": "navigate", "view": "qualification", "label": "前往资质审核"}
    if res["status"] == "pending_review":
        reply = f"资质审核 AI 初筛已通过，已提交审核员确认（{res['qualification_id']}）。审核员确认通过后类目准入生效。"
        return res, reply, {"type": "navigate", "view": "mine", "label": "查看我的记录"}
    reply = res.get("message", "资质审核请求未完成，请检查资料。")
    return res, reply, {"type": "navigate", "view": "qualification", "label": "前往资质审核"}


# ================= 统一入口 =================
async def run(req: AgentRequest, session: dict) -> dict:
    request_id = "REQ-" + uuid.uuid4().hex[:8].upper()
    trace: list[dict] = []

    # 1) 规则前置拦截（五类社交/元问题，零 Token）
    intercept = rule_pre_intercept(req.query) if req.query and not req.payload else None
    if intercept:
        trace.append({"node": "rule_pre_intercept", "status": "pass", "detail": f"命中「{intercept['category']}」· 零 Token 直接回复"})
        resp = AgentResponse(
            request_id=request_id,
            route="social_meta",
            route_label=f"规则前置拦截 · {intercept['category']}",
            mode="rule_intercept",
            confidence=1.0,
            reason=f"命中五类社交/元问题规则：{intercept['category']}，不调用 LLM 路由与业务 Agent",
            reply=intercept["reply"],
            result={"category": intercept["category"]},
            trace=trace,
        )
        db.log_audit(session.get("display_name", "用户"), "统一入口", "orchestrator", request_id, {"route": "social_meta", "mode": "rule_intercept"})
        return resp.model_dump()

    # 2) 意图路由（六标签）
    decision = await _route_intent(req)
    intent = decision["intent"]
    route_label = INTENTS.get(intent, intent)
    confidence = float(decision.get("confidence", 0.8))
    reason = decision.get("reason", "")
    src_label = "显式指定" if decision.get("source") == "explicit" else ("LLM 路由" if decision.get("source") == "llm" else "规则路由")
    trace.append({
        "node": "intent_router",
        "status": "pass",
        "detail": f"{src_label} → {intent}（{route_label}），置信度 {confidence:.2f}；{reason}",
    })

    mode = "direct"
    result: dict = {}
    action: Optional[dict] = None
    pipeline: Optional[dict] = None

    try:
        if intent == "policy_qa":
            qa = await qa_agent.ask(req.query)
            result = qa
            reply = qa.get("answer", "")
            trace.append({"node": "policy_qa", "status": "pass", "detail": f"规则问答 Agent 执行完成（{'Redis 精确匹配' if qa.get('mode') == 'faq' else 'LLM 通用回答'}）"})

        elif intent == "clarify":
            mode = "clarify"
            reply = (
                "我暂时没能判断您要办理哪类治理业务。您可以这样说：\n"
                "• 「滋补营养品需要什么资质？」——规则问答\n"
                "• 「帮我审查这个拍品」——拍品发布审查\n"
                "• 「我要提交商家资质审核」——商家资质审核\n"
                "• 「我想对违规处罚发起申诉」——违规申诉\n"
                "• 「我要入驻和田玉并发布拍品」——Pipeline 串联"
            )
            result = {"suggestions": [
                "滋补营养品需要什么资质？",
                "帮我审查一个拍品",
                "我要提交商家资质审核",
                "我想发起违规申诉",
            ]}
            trace.append({"node": "clarify", "status": "pass", "detail": "置信度不足或与治理业务无关，返回澄清引导"})

        elif intent == "listing_review":
            listing = (req.payload or {}).get("listing")
            if listing:
                result, reply, action = await _direct_listing(session, listing)
                st = "blocked" if result.get("status") == "blocked" else "pass"
                trace.append({"node": "listing_review", "status": st, "detail": "单 Agent 直达 · 拍品审查 Agent 执行完成" if st == "pass" else "单 Agent 直达 · 资质前置校验拦截"})
            else:
                reply = "已定位到拍品发布审查 Agent。请前往拍品审查页填写拍品资料并提交审查；若该类目尚未通过资质审核，系统会引导您先完成资质审核。"
                result = {"guide": True, "agent": "listing_review"}
                action = {"type": "navigate", "view": "listing", "label": "前往拍品审查"}
                trace.append({"node": "listing_review", "status": "guide", "detail": "单 Agent 直达 · 返回业务页引导卡片"})

        elif intent == "qualification_audit":
            qual_payload = (req.payload or {}).get("qualification")
            if qual_payload:
                result, reply, action = await _direct_qualification(session, qual_payload)
                st = "pass" if result.get("status") in ("pending_review", "reused") else "failed"
                trace.append({"node": "qualification_audit", "status": st, "detail": f"单 Agent 直达 · 资质审核返回 {result.get('status')}"})
            else:
                reply = "已定位到商家资质审核 Agent。请前往资质审核页上传营业执照、食品经营许可证、品牌授权书、质检报告或鉴定证书，AI 三轨初筛通过后由审核员确认。"
                result = {"guide": True, "agent": "qualification_audit"}
                action = {"type": "navigate", "view": "qualification", "label": "前往资质审核"}
                trace.append({"node": "qualification_audit", "status": "guide", "detail": "单 Agent 直达 · 返回业务页引导卡片"})

        elif intent == "appeal":
            cases = [c for c in APPEAL_CASES if c.get("tenant_id") == session.get("tenant_id") and c.get("merchant_id") == session.get("merchant_id")]
            reply = (
                "已定位到违规申诉 Agent。违规申诉包含五个阶段：通知解读 → 证据提交 → 事实核验 → 整改方案 → 复核报告。"
                + (f"您当前有 {len(cases)} 个可申诉案例，请前往申诉页开始。" if cases else "您当前没有待申诉的违规案例。")
            )
            result = {"guide": True, "agent": "appeal", "case_ids": [c["case_id"] for c in cases]}
            action = {"type": "navigate", "view": "appeal", "label": "前往违规申诉"}
            trace.append({"node": "appeal", "status": "guide", "detail": f"单 Agent 直达 · 返回业务页引导卡片（可申诉案例 {len(cases)} 个）"})

        elif intent == "multi_agent":
            mode = "pipeline"
            pipeline, reply, action = await _run_pipeline(session, req, request_id)
            for item in pipeline.get("trace", []):
                trace.append({"node": item.get("node", "pipeline"), "status": item.get("status", "pass"), "detail": item.get("detail", "")})
            result = {"pipeline_id": pipeline.get("pipeline_id"), "status": pipeline.get("status")}
        else:
            mode = "clarify"
            reply = "暂不支持该意图，请重新描述您的治理诉求。"

    except Exception as exc:
        # 统一异常兜底：不把堆栈抛给前端，返回可恢复的失败结果
        trace.append({"node": "fallback", "status": "failed", "detail": f"执行异常已兜底：{type(exc).__name__}: {exc}"})
        reply = f"处理过程中出现异常，已为您兜底：{exc}。请稍后重试，或前往对应业务页完成操作。"
        result = {"error": str(exc)}
        action = None

    resp = AgentResponse(
        request_id=request_id,
        route=intent,
        route_label=route_label,
        mode=mode,
        confidence=confidence,
        reason=reason,
        reply=reply,
        result=result,
        trace=trace,
        action=action,
        pipeline=pipeline,
    )
    db.log_audit(session.get("display_name", "用户"), "统一入口", "orchestrator", request_id, {"route": intent, "mode": mode, "confidence": confidence})
    return resp.model_dump()
