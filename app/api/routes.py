import json
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db, faq, store
from app.agents import appeal as appeal_agent
from app.agents import listing_review as listing_agent
from app.agents import orchestrator as orchestrator_agent
from app.agents import policy_qa as qa_agent
from app.agents import qualification_audit as qual_agent
from app.categories import CATEGORY_NAMES, CATEGORY_RULE_BY_NAME, DOC_FLAGS
from app.config import UPLOAD_DIR, settings
from app.samples import APPEAL_CASES, LISTING_SAMPLES, QUALIFICATION_SAMPLES

router = APIRouter()

ALLOWED_EXTS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD = 10 * 1024 * 1024


# ================= Session / Permission =================
def get_session(request: Request) -> dict:
    sid = request.headers.get("X-Session-Id", "").strip()
    profile = store.get_session(sid)
    if not profile:
        raise HTTPException(status_code=401, detail="请先登录")
    return profile


def require_reviewer(session: dict = Depends(get_session)) -> dict:
    if session.get("role") != "reviewer":
        raise HTTPException(status_code=403, detail="仅审核员可访问")
    return session


def require_merchant(session: dict = Depends(get_session)) -> dict:
    if session.get("role") != "merchant":
        raise HTTPException(status_code=403, detail="仅商家可访问")
    return session


def _session_id(request: Request) -> str:
    return request.headers.get("X-Session-Id", "").strip()


class LoginRequest(BaseModel):
    role: str = "merchant"
    tenant_id: Optional[str] = None
    merchant_id: Optional[str] = None


class QARequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)


class ListingRequest(BaseModel):
    title: str = ""
    category: str = ""
    price: float = 0
    description: str = ""
    qualifications: list[str] = Field(default_factory=list)
    pipeline_id: Optional[str] = None


class QualificationConfirmRequest(BaseModel):
    action: str = "approve"
    comment: str = ""


class AppealStartRequest(BaseModel):
    case_id: str


class AppealChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)


class ReviewerDecisionRequest(BaseModel):
    action: str
    comment: str = ""


# ================= File validation =================
def _safe_filename(name: str) -> str:
    name = Path(name or "file").name
    return name.replace(" ", "_")[:80] or "file"


def _validate_upload(filename: str, content: bytes) -> tuple[bool, str, str]:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        return False, "仅支持 PDF / JPG / PNG 格式", ext
    if not content or len(content) < 64:
        return False, "文件内容为空或过小，疑似无效文件", ext
    if len(content) > MAX_UPLOAD:
        return False, "文件超过 10MB 限制", ext
    if ext == ".pdf" and not content.startswith(b"%PDF"):
        return False, "文件头不是合法 PDF", ext
    if ext == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return False, "文件头不是合法 PNG 图片", ext
    if ext in (".jpg", ".jpeg") and not content.startswith(b"\xff\xd8\xff"):
        return False, "文件头不是合法 JPG 图片", ext
    return True, "", ext


def _save_bytes(tenant_id: str, merchant_id: str, subdir: str, filename: str, content: bytes) -> str:
    folder = UPLOAD_DIR / tenant_id / merchant_id / subdir
    folder.mkdir(parents=True, exist_ok=True)
    safe = _safe_filename(filename)
    path = folder / f"{uuid.uuid4().hex[:6]}_{safe}"
    path.write_bytes(content)
    return str(path.relative_to(UPLOAD_DIR.parent)).replace("\\", "/")


# ================= Login / options =================
@router.get("/login/options")
async def login_options():
    state = store.get_state()
    return {"tenants": state.get("tenants", [])}


@router.post("/login")
async def login(req: LoginRequest):
    state = store.get_state()
    if req.role == "reviewer":
        profile = {
            "role": "reviewer",
            "display_name": "平台审核员",
            "name": "平台审核员",
            "tenant_id": None,
            "tenant_name": "全平台",
            "merchant_id": None,
            "merchant_name": None,
            "shop_name": None,
        }
        sid = store.create_session(profile)
        return {"session_id": sid, "profile": profile}
    if req.role == "merchant":
        tenant = store.find_tenant(state, req.tenant_id or "")
        merchant = store.find_merchant(state, req.tenant_id or "", req.merchant_id or "")
        if not tenant or not merchant:
            raise HTTPException(status_code=400, detail="租户或商家不存在")
        profile = {
            "role": "merchant",
            "display_name": merchant["shop_name"],
            "name": merchant["name"],
            "tenant_id": tenant["id"],
            "tenant_name": tenant["name"],
            "merchant_id": merchant["id"],
            "merchant_name": merchant["name"],
            "shop_name": merchant["shop_name"],
        }
        sid = store.create_session(profile)
        db.log_audit(profile["display_name"], "登录", "session", sid[:8], {"role": "merchant"})
        return {"session_id": sid, "profile": profile}
    raise HTTPException(status_code=400, detail="不支持的登录角色")


@router.get("/me")
async def me(request: Request, session: dict = Depends(get_session)):
    return {"profile": session, "session_id": _session_id(request)}


@router.post("/logout")
async def logout(request: Request):
    store.delete_session(_session_id(request))
    return {"ok": True}


@router.get("/categories")
async def categories(session: dict = Depends(get_session)):
    return {"items": CATEGORY_NAMES}


# ================= Overview / charts =================
def _charts() -> dict:
    return {
        "radar": [
            {"label": "审核效率", "value": 92},
            {"label": "违规召回", "value": 90},
            {"label": "条款引用", "value": 92},
            {"label": "人工复核", "value": 85},
            {"label": "资质合规", "value": 94},
            {"label": "响应速度", "value": 88},
        ],
        "trend": [
            {"day": "周一", "value": 42},
            {"day": "周二", "value": 58},
            {"day": "周三", "value": 51},
            {"day": "周四", "value": 73},
            {"day": "周五", "value": 68},
            {"day": "周六", "value": 84},
            {"day": "周日", "value": 96},
        ],
    }


def _llm_info() -> dict:
    return {
        "llm_ready": settings.api_ready,
        "llm_mode": "api" if settings.api_ready else "mock",
        "llm_model": settings.deepseek_model,
    }


def _reviewer_stats(state: dict) -> dict:
    """审核员端：待办数量、已处理数量与构成，以及用于前端自动刷新的签名。"""
    quals = list((state.get("qualification_submissions") or {}).values())
    listings = list((state.get("listing_reviews") or {}).values())
    appeals = list((state.get("appeals") or {}).values())

    pending_quals = [x for x in quals if x.get("status") == "pending_review"]
    pending_listings = [x for x in listings if x.get("review_status") == "pending_reviewer"]
    pending_appeals = [x for x in appeals if x.get("review_status") == "pending_review"]

    processed_quals = [x for x in quals if x.get("status") in ("approved", "rejected")]
    processed_listings = [x for x in listings if x.get("review_status") == "reviewed"]
    processed_appeals = [x for x in appeals if x.get("review_status") == "reviewed"]

    q_approved = sum(1 for x in processed_quals if x.get("status") == "approved")
    q_rejected = len(processed_quals) - q_approved
    l_approved = sum(1 for x in processed_listings if (x.get("reviewer_decision") or {}).get("action") == "approve")
    l_rejected = len(processed_listings) - l_approved
    a_revoked = sum(1 for x in processed_appeals if x.get("penalty_revoked"))
    a_maintained = len(processed_appeals) - a_revoked

    pending_ids = sorted(
        [f"q:{x.get('qualification_id')}" for x in pending_quals]
        + [f"l:{x.get('review_id')}" for x in pending_listings]
        + [f"a:{x.get('appeal_id')}" for x in pending_appeals]
    )
    return {
        "pending_qualifications": len(pending_quals),
        "pending_listings": len(pending_listings),
        "pending_appeals": len(pending_appeals),
        "pending_total": len(pending_quals) + len(pending_listings) + len(pending_appeals),
        "processed_qualifications": len(processed_quals),
        "processed_listings": len(processed_listings),
        "processed_appeals": len(processed_appeals),
        "processed_total": len(processed_quals) + len(processed_listings) + len(processed_appeals),
        "qualification_approved": q_approved,
        "qualification_rejected": q_rejected,
        "listing_approved": l_approved,
        "listing_rejected": l_rejected,
        "appeal_revoked": a_revoked,
        "appeal_maintained": a_maintained,
        "pending_signature": "|".join(pending_ids),
    }


@router.get("/overview")
async def overview(session: dict = Depends(get_session)):
    state = store.get_state()
    role = session.get("role")
    listings = list((state.get("listing_reviews") or {}).values())
    quals = list((state.get("qualification_submissions") or {}).values())
    appeals = list((state.get("appeals") or {}).values())
    if role == "merchant":
        tid, mid = session["tenant_id"], session["merchant_id"]
        listings = [x for x in listings if x.get("tenant_id") == tid and x.get("merchant_id") == mid]
        quals = [x for x in quals if x.get("tenant_id") == tid and x.get("merchant_id") == mid]
        appeals = [x for x in appeals if x.get("tenant_id") == tid and x.get("merchant_id") == mid]
    data = {
        "faq_count": faq.count(),
        "faq_keys": faq.key_count(),
        "listing_reviews": len(listings),
        "qualification_reviews": len(quals),
        "qualification_pending": sum(1 for x in quals if x.get("status") == "pending_review"),
        "appeals": len(appeals),
        "agents": 4,
        **_llm_info(),
        **_charts(),
    }
    return data


# ================= Rule QA =================
@router.get("/faq/examples")
async def faq_examples(session: dict = Depends(get_session)):
    return {"items": faq.examples(8)}


@router.post("/qa/ask")
async def qa_ask(req: QARequest, session: dict = Depends(get_session)):
    result = await qa_agent.ask(req.question)
    db.log_audit(session.get("display_name", "用户"), "规则问答", "qa", result.get("mode", ""), {"question": req.question, "matched": result.get("matched")})
    return result


# ================= Samples =================
@router.get("/samples")
async def samples(session: dict = Depends(get_session)):
    cases = APPEAL_CASES
    if session.get("role") == "merchant":
        cases = [c for c in APPEAL_CASES if c["tenant_id"] == session.get("tenant_id") and c["merchant_id"] == session.get("merchant_id")]
    return {
        "listing_samples": LISTING_SAMPLES,
        "qualification_samples": QUALIFICATION_SAMPLES,
        "appeal_cases": cases,
        "categories": CATEGORY_NAMES,
    }


# ================= Orchestrator 统一入口 =================
@router.post("/orchestrator/run")
async def orchestrator_run(req: orchestrator_agent.AgentRequest, session: dict = Depends(require_merchant)):
    """统一入口：规则拦截 → 六标签意图路由 → 单 Agent 直达 / Pipeline 串联。"""
    return await orchestrator_agent.run(req, session)


@router.get("/orchestrator/pipelines")
async def orchestrator_pipelines(session: dict = Depends(require_merchant)):
    state = store.get_state()
    items = [
        v for v in (state.get("governance_pipelines") or {}).values()
        if v.get("tenant_id") == session["tenant_id"] and v.get("merchant_id") == session["merchant_id"]
    ]
    items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return {"items": [{k: v for k, v in p.items() if k != "listing_payload"} for p in items]}


# ================= Listing Review =================
@router.post("/listings/review")
async def listings_review(req: ListingRequest, session: dict = Depends(require_merchant)):
    state = store.get_state()
    if not store.is_approved(state, session["tenant_id"], session["merchant_id"], req.category):
        raise HTTPException(status_code=403, detail=f"类目「{req.category}」尚未通过资质审核，请先完成该类目资质审核并由审核员确认通过")
    listing = req.model_dump(exclude={"pipeline_id"})
    result = await listing_agent.review_listing(listing)
    result.update({
        "tenant_id": session["tenant_id"],
        "tenant_name": session["tenant_name"],
        "merchant_id": session["merchant_id"],
        "merchant_name": session["merchant_name"],
        "shop_name": session["shop_name"],
        "submitted_at": store.now(),
    })
    if req.pipeline_id:
        result["source"] = "pipeline"
        result["pipeline_id"] = req.pipeline_id
    low_score = result["weighted_score"] < 80 or result["decision"] in ("manual", "reject")
    result["review_status"] = "pending_reviewer" if low_score else "auto_done"
    result["reviewer_decision"] = None
    state.setdefault("listing_reviews", {})[result["review_id"]] = result
    store.save_state(state)
    db.log_audit(session.get("display_name", "商家"), "提交拍品审查", "listing", result["review_id"], {"decision": result["decision"], "score": result["weighted_score"], "pipeline_id": req.pipeline_id or ""})
    if req.pipeline_id:
        pipeline = orchestrator_agent.attach_listing_to_pipeline(
            req.pipeline_id, session["tenant_id"], session["merchant_id"], req.category, result
        )
        if pipeline:
            result["pipeline"] = pipeline
    return result


@router.get("/merchant/listings")
async def merchant_listings(session: dict = Depends(require_merchant)):
    state = store.get_state()
    items = [v for v in (state.get("listing_reviews") or {}).values() if v.get("tenant_id") == session["tenant_id"] and v.get("merchant_id") == session["merchant_id"]]
    items.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    return {"items": items}


@router.get("/merchant/qualifications")
async def merchant_qualifications(session: dict = Depends(require_merchant)):
    state = store.get_state()
    items = [v for v in (state.get("qualification_submissions") or {}).values() if v.get("tenant_id") == session["tenant_id"] and v.get("merchant_id") == session["merchant_id"]]
    items.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    return {"items": items}


@router.get("/merchant/appeals")
async def merchant_appeals(session: dict = Depends(require_merchant)):
    state = store.get_state()
    items = [v for v in (state.get("appeals") or {}).values() if v.get("tenant_id") == session["tenant_id"] and v.get("merchant_id") == session["merchant_id"]]
    items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return {"items": items}


@router.get("/merchant/records")
async def merchant_records(session: dict = Depends(require_merchant)):
    """商家“我的”页面：个人信息、健康度、已获批类目与全部提交记录；同时用于前端自动刷新。"""
    state = store.get_state()
    tid, mid = session["tenant_id"], session["merchant_id"]
    quals = [v for v in (state.get("qualification_submissions") or {}).values() if v.get("tenant_id") == tid and v.get("merchant_id") == mid]
    listings = [v for v in (state.get("listing_reviews") or {}).values() if v.get("tenant_id") == tid and v.get("merchant_id") == mid]
    appeals = [v for v in (state.get("appeals") or {}).values() if v.get("tenant_id") == tid and v.get("merchant_id") == mid]
    pipelines = [v for v in (state.get("governance_pipelines") or {}).values() if v.get("tenant_id") == tid and v.get("merchant_id") == mid]
    quals.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    listings.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    appeals.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    pipelines.sort(key=lambda x: x.get("updated_at", ""), reverse=True)

    approved = [x for x in state.get("approved_qualifications", []) if x.get("tenant_id") == tid and x.get("merchant_id") == mid]
    approved_by_cat = {x.get("category"): x for x in approved if x.get("category") in CATEGORY_RULE_BY_NAME}
    approved_names = [c for c in CATEGORY_NAMES if c in approved_by_cat]

    q_approved = sum(1 for q in quals if q.get("status") == "approved")
    q_rejected = sum(1 for q in quals if q.get("status") == "rejected")
    q_failed = sum(1 for q in quals if q.get("status") == "precheck_failed")
    q_pending = sum(1 for q in quals if q.get("status") == "pending_review")
    l_pending = sum(1 for l in listings if l.get("review_status") == "pending_reviewer")
    l_reviewed = sum(1 for l in listings if l.get("review_status") == "reviewed")
    l_rejected = sum(1 for l in listings if l.get("review_status") == "reviewed" and (l.get("reviewer_decision") or {}).get("action") == "reject")
    a_pending = sum(1 for a in appeals if a.get("review_status") == "pending_review")
    a_reviewed = sum(1 for a in appeals if a.get("review_status") == "reviewed")
    a_revoked = sum(1 for a in appeals if a.get("penalty_revoked"))

    # 店铺合规健康度（Demo 用确定性规则计算）
    score = 60 + round(len(approved_names) / max(1, len(CATEGORY_NAMES)) * 30)
    score -= min(9, q_rejected * 3)
    score -= min(4, q_failed * 1)
    score -= min(6, l_rejected * 2)
    score += min(4, a_revoked * 2)
    score = max(45, min(98, score))
    if score >= 88:
        level, note = "优秀", "资质齐全、审核记录良好，保持合规经营"
    elif score >= 75:
        level, note = "良好", "基础合规良好，建议完善更多类目资质"
    elif score >= 60:
        level, note = "一般", "建议尽快完成资质审核并处理待办事项"
    else:
        level, note = "待提升", "存在较多异常记录，请尽快整改"

    stats = {
        "listing_count": len(listings),
        "listing_pending": l_pending,
        "listing_reviewed": l_reviewed,
        "qualification_count": len(quals),
        "qualification_pending": q_pending,
        "qualification_approved": q_approved,
        "qualification_rejected": q_rejected,
        "qualification_precheck_failed": q_failed,
        "appeal_count": len(appeals),
        "appeal_pending": a_pending,
        "appeal_reviewed": a_reviewed,
        "appeal_revoked": a_revoked,
        "pipeline_count": len(pipelines),
        "approved_categories": len(approved_names),
        "total_categories": len(CATEGORY_NAMES),
    }

    sig_parts = []
    for q in quals:
        sig_parts.append(f"q:{q.get('qualification_id')}:{q.get('status')}:{q.get('reviewed_at', '')}")
    for l in listings:
        sig_parts.append(f"l:{l.get('review_id')}:{l.get('review_status')}:{l.get('decision')}:{(l.get('reviewer_decision') or {}).get('action', '')}")
    for a in appeals:
        sig_parts.append(
            f"a:{a.get('appeal_id')}:{a.get('review_status')}:{int(bool(a.get('penalty_revoked')))}:"
            f"{len(a.get('evidence_files') or [])}:{a.get('review_result', '')}"
        )
    for p in pipelines:
        sig_parts.append(
            f"p:{p.get('pipeline_id')}:{p.get('status')}:{(p.get('stage1') or {}).get('status', '')}:"
            f"{(p.get('stage2') or {}).get('status', '')}:{(p.get('stage2') or {}).get('review_id', '')}"
        )

    return {
        "profile": session,
        "stats": stats,
        "health": {"score": score, "level": level, "note": note},
        "approved_categories": [
            {
                "category": c,
                "approved_at": approved_by_cat[c].get("approved_at", ""),
                "qualification_id": approved_by_cat[c].get("qualification_id", ""),
            }
            for c in approved_names
        ],
        "all_categories": CATEGORY_NAMES,
        "qualifications": quals,
        "listings": listings,
        "appeals": appeals,
        "pipelines": [{k: v for k, v in p.items() if k != "listing_payload"} for p in pipelines],
        "signature": "|".join(sig_parts),
        "updated_at": store.now(),
    }


# ================= Qualification Audit =================
@router.post("/qualifications/submit")
async def qualifications_submit(request: Request, session: dict = Depends(require_merchant)):
    form = await request.form()
    merchant_name = str(form.get("merchant_name") or session["merchant_name"]).strip()
    category = str(form.get("category") or "").strip()
    pipeline_id = str(form.get("pipeline_id") or "").strip()
    if category not in CATEGORY_RULE_BY_NAME:
        raise HTTPException(status_code=400, detail="未知类目")
    qid = "QR-" + uuid.uuid4().hex[:8].upper()
    docs: dict = {
        "has_business_license": False,
        "has_food_license": False,
        "has_brand_auth": False,
        "has_test_report": False,
        "has_appraisal_cert": False,
        "deposit_paid": str(form.get("deposit_paid") or "").lower() in ("true", "1", "on", "yes"),
        "license_expired": str(form.get("license_expired") or "").lower() in ("true", "1", "on", "yes"),
        "auth_company_name": str(form.get("auth_company_name") or "").strip(),
        "brand_name": str(form.get("brand_name") or "").strip(),
        "auth_brand_name": str(form.get("auth_brand_name") or "").strip(),
        "file_issues": [],
        "files": {},
    }
    file_issues = []
    files_meta = {}
    # 真实上传文件：字段名就是资质中文名，如「营业执照」
    for label in DOC_FLAGS:
        value = form.get(label)
        if isinstance(value, StarletteUploadFile) and value.filename:
            content = await value.read()
            ok, reason, _ext = _validate_upload(value.filename, content)
            if not ok:
                file_issues.append({"doc": label, "reason": reason})
                continue
            rel_path = _save_bytes(session["tenant_id"], session["merchant_id"], f"qualifications/{qid}", f"{label}_{value.filename}", content)
            meta = {
                "doc": label,
                "name": value.filename,
                "size": len(content),
                "content_type": value.content_type or "",
                "path": rel_path,
                "sample": False,
            }
            files_meta[label] = meta
            docs[DOC_FLAGS[label]] = True
    # 演示样例文件（不要求真实上传字节，标记 sample=true）
    raw_demo = form.get("demo_docs")
    if raw_demo:
        try:
            demo_labels = json.loads(str(raw_demo))
        except Exception:
            demo_labels = []
        if isinstance(demo_labels, list):
            for label in demo_labels:
                if label in DOC_FLAGS and label not in files_meta:
                    docs[DOC_FLAGS[label]] = True
                    files_meta[label] = {
                        "doc": label,
                        "name": f"{label}_样例.pdf",
                        "size": 262144,
                        "content_type": "application/pdf",
                        "path": "",
                        "sample": True,
                    }
    docs["file_issues"] = file_issues
    docs["files"] = files_meta
    payload = {"qualification_id": qid, "merchant_name": merchant_name, "category": category, "docs": docs}
    pre = await qual_agent.precheck_qualification(payload)
    display = pre["display"]
    meta_info = {
        "tenant_id": session["tenant_id"],
        "tenant_name": session["tenant_name"],
        "merchant_id": session["merchant_id"],
        "merchant_name": session["merchant_name"],
        "shop_name": session["shop_name"],
        "submitted_at": store.now(),
        "files": files_meta,
        "uploaded_labels": list(files_meta.keys()),
        "pipeline_id": pipeline_id,
        "source": "pipeline" if pipeline_id else "page",
    }
    display.update(meta_info)
    state = store.get_state()
    if not pre["passed"]:
        record = {
            "qualification_id": qid,
            "status": "precheck_failed",
            "category": category,
            "display": display,
            "issues": display.get("issues", []),
            "summary": display.get("summary", ""),
            "reviewer_decision": None,
            **meta_info,
        }
        state.setdefault("qualification_submissions", {})[qid] = record
        store.save_state(state)
        db.log_audit(session.get("display_name", "商家"), "提交资质审核（AI初筛未通过）", "qualification", qid, {"issues": len(display.get("issues", []))})
        linked_pipeline = orchestrator_agent.attach_qualification_to_pipeline(
            pipeline_id, session["tenant_id"], session["merchant_id"], category, qid,
            "precheck_failed", display.get("summary", ""), display.get("issues", []),
        )
        resp = {"qualification_id": qid, "status": "precheck_failed", "display": display, "issues": display.get("issues", []), "summary": display.get("summary", "")}
        if linked_pipeline:
            resp["pipeline"] = linked_pipeline
        return resp
    result = await qual_agent.submit_qualification(payload, qualification_id=qid)
    graph_display = result["display"]
    graph_display.update(meta_info)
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
    db.log_audit(session.get("display_name", "商家"), "提交资质审核（AI初筛通过）", "qualification", qid, {"category": category})
    linked_pipeline = orchestrator_agent.attach_qualification_to_pipeline(
        pipeline_id, session["tenant_id"], session["merchant_id"], category, qid,
        "pending_review", graph_display.get("summary", ""), [],
    )
    resp = {"qualification_id": qid, "status": "pending_review", "display": graph_display, "issues": [], "summary": graph_display.get("summary", "")}
    if linked_pipeline:
        resp["pipeline"] = linked_pipeline
    return resp


@router.post("/qualifications/{qualification_id}/confirm")
async def qualifications_confirm(qualification_id: str, req: QualificationConfirmRequest, session: dict = Depends(require_reviewer)):
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 必须是 approve 或 reject")
    state = store.get_state()
    rec = (state.get("qualification_submissions") or {}).get(qualification_id)
    if not rec:
        raise HTTPException(status_code=404, detail="资质审核记录不存在")
    if rec.get("status") != "pending_review":
        raise HTTPException(status_code=400, detail="该记录不在待审核状态")
    try:
        result = await qual_agent.confirm_qualification(qualification_id, req.action, req.comment)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"确认失败：{exc}")
    final = result.get("final_decision", "rejected")
    rec["status"] = final
    rec["reviewer_decision"] = {"action": req.action, "comment": req.comment, "reviewer": session.get("display_name", "平台审核员")}
    rec["final_summary"] = result.get("final_summary", "")
    rec["reviewed_at"] = store.now()
    rec["display"] = {**rec.get("display", {}), **result.get("display", {})}
    rec["display"].update({
        "tenant_id": rec.get("tenant_id"),
        "tenant_name": rec.get("tenant_name"),
        "merchant_id": rec.get("merchant_id"),
        "shop_name": rec.get("shop_name"),
        "files": rec.get("files", {}),
        "uploaded_labels": rec.get("uploaded_labels", []),
    })
    if final == "approved":
        store.add_approved(state, rec["tenant_id"], rec["merchant_id"], rec["merchant_name"], rec.get("category") or rec.get("display", {}).get("category", ""), qualification_id)
    store.save_state(state)
    # 若该资质正在被「资质审核 → 拍品审查」Pipeline 等待，审核确认后自动续跑拍品审查
    try:
        resumed = await orchestrator_agent.resume_pipelines_for_qualification(qualification_id, final, req.comment)
        if resumed:
            result["resumed_pipelines"] = [p.get("pipeline_id") for p in resumed]
    except Exception as exc:
        result["pipeline_resume_error"] = str(exc)
    db.log_audit(session.get("display_name", "审核员"), "确认资质审核", "qualification", qualification_id, {"action": req.action, "comment": req.comment})
    return result


# ================= Reviewer: overview & queues =================
@router.get("/reviewer/overview")
async def reviewer_overview(session: dict = Depends(require_reviewer)):
    state = store.get_state()
    tenants = state.get("tenants", [])
    return {
        "tenants": tenants,
        "tenants_count": len(tenants),
        "merchants_count": sum(len(t.get("merchants", [])) for t in tenants),
        "faq_count": faq.count(),
        **_llm_info(),
        **_charts(),
        **_reviewer_stats(state),
    }


@router.get("/reviewer/counters")
async def reviewer_counters(session: dict = Depends(require_reviewer)):
    """轻量轮询接口：返回待办/已处理统计与待办签名，用于自动刷新。"""
    state = store.get_state()
    return {**_reviewer_stats(state), "updated_at": store.now()}


@router.get("/reviewer/qualifications")
async def reviewer_qualifications(session: dict = Depends(require_reviewer)):
    state = store.get_state()
    items = [v for v in (state.get("qualification_submissions") or {}).values() if v.get("status") == "pending_review"]
    items.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    return {"items": items}


@router.get("/reviewer/listing-tasks")
async def reviewer_listing_tasks(session: dict = Depends(require_reviewer)):
    state = store.get_state()
    items = [v for v in (state.get("listing_reviews") or {}).values() if v.get("review_status") == "pending_reviewer"]
    items.sort(key=lambda x: x.get("submitted_at", ""), reverse=True)
    return {"items": items}


@router.post("/reviewer/listings/{review_id}/decide")
async def reviewer_listing_decide(review_id: str, req: ReviewerDecisionRequest, session: dict = Depends(require_reviewer)):
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 必须是 approve 或 reject")
    state = store.get_state()
    rec = (state.get("listing_reviews") or {}).get(review_id)
    if not rec:
        raise HTTPException(status_code=404, detail="拍品审查记录不存在")
    rec["review_status"] = "reviewed"
    rec["reviewer_decision"] = {"action": req.action, "comment": req.comment, "reviewer": session.get("display_name", "平台审核员")}
    rec["decision"] = "pass" if req.action == "approve" else "reject"
    rec["decision_label"] = "通过" if req.action == "approve" else "驳回"
    rec["reviewed_at"] = store.now()
    store.save_state(state)
    db.log_audit(session.get("display_name", "审核员"), "复核低分拍品", "listing", review_id, {"action": req.action, "comment": req.comment})
    return rec


@router.get("/reviewer/appeal-tasks")
async def reviewer_appeal_tasks(session: dict = Depends(require_reviewer)):
    state = store.get_state()
    items = [v for v in (state.get("appeals") or {}).values() if v.get("review_status") == "pending_review"]
    items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return {"items": items}


@router.post("/reviewer/appeals/{appeal_id}/decide")
async def reviewer_appeal_decide(appeal_id: str, req: ReviewerDecisionRequest, session: dict = Depends(require_reviewer)):
    if req.action not in ("sufficient", "insufficient"):
        raise HTTPException(status_code=400, detail="action 必须是 sufficient 或 insufficient")
    state = store.get_state()
    rec = (state.get("appeals") or {}).get(appeal_id)
    if not rec:
        raise HTTPException(status_code=404, detail="申诉记录不存在")
    rec["review_status"] = "reviewed"
    rec["penalty_revoked"] = req.action == "sufficient"
    rec["review_result"] = "证据充足，撤销违规处罚" if req.action == "sufficient" else "证据不足，维持原处罚"
    rec["reviewer_decision"] = {"action": req.action, "comment": req.comment, "reviewer": session.get("display_name", "平台审核员")}
    rec["updated_at"] = store.now()
    rec["reviewed_at"] = rec["updated_at"]
    store.save_state(state)
    db.log_audit(session.get("display_name", "审核员"), "审核申诉证据", "appeal", appeal_id, {"action": req.action, "comment": req.comment})
    return rec


# ================= Appeal (merchant) =================
@router.post("/appeals/start")
async def appeals_start(req: AppealStartRequest, session: dict = Depends(require_merchant)):
    case = next((c for c in APPEAL_CASES if c["case_id"] == req.case_id), None)
    if not case:
        raise HTTPException(status_code=404, detail="案例不存在")
    if case.get("merchant_id") != session["merchant_id"] or case.get("tenant_id") != session["tenant_id"]:
        raise HTTPException(status_code=403, detail="无权访问其他商家案例")
    result = await appeal_agent.start_appeal(req.case_id)
    state = store.get_state()
    aid = result["appeal_id"]
    now = store.now()
    rec = {
        "appeal_id": aid,
        "case_id": result["case_id"],
        "tenant_id": session["tenant_id"],
        "tenant_name": session["tenant_name"],
        "merchant_id": session["merchant_id"],
        "merchant_name": session["merchant_name"],
        "shop_name": session["shop_name"],
        "violation_type": result.get("violation_type", ""),
        "penalty": result.get("penalty", ""),
        "rule_basis": result.get("rule_basis", ""),
        "description": result.get("description", ""),
        "stage": result.get("stage", "通知解读"),
        "stage_index": result.get("stage_index", 0),
        "evidence_list": result.get("evidence_list", []),
        "evidence_gaps": result.get("evidence_gaps", []),
        "required_evidence": result.get("required_evidence", []),
        "history": result.get("history", []),
        "report": result.get("report"),
        "evidence_files": [],
        "review_status": "draft",
        "penalty_revoked": False,
        "review_result": "",
        "created_at": now,
        "updated_at": now,
    }
    state.setdefault("appeals", {})[aid] = rec
    store.save_state(state)
    db.log_audit(session.get("display_name", "商家"), "发起申诉", "appeal", aid, {"case_id": req.case_id})
    result["review_status"] = "draft"
    result["penalty_revoked"] = False
    result["evidence_files"] = []
    return result


@router.post("/appeals/{appeal_id}/chat")
async def appeals_chat(appeal_id: str, req: AppealChatRequest, session: dict = Depends(require_merchant)):
    state = store.get_state()
    rec = (state.get("appeals") or {}).get(appeal_id)
    if not rec:
        raise HTTPException(status_code=404, detail="申诉记录不存在")
    if rec.get("merchant_id") != session["merchant_id"] or rec.get("tenant_id") != session["tenant_id"]:
        raise HTTPException(status_code=403, detail="无权访问其他商家申诉")
    try:
        result = await appeal_agent.chat_appeal(appeal_id, req.message)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"申诉对话失败：{exc}")
    merged_evidence = list(dict.fromkeys([*(rec.get("evidence_list") or []), *(result.get("evidence_list") or [])]))
    gaps = [x for x in rec.get("required_evidence", []) if x not in merged_evidence]
    rec["stage"] = result.get("stage", rec.get("stage"))
    rec["stage_index"] = result.get("stage_index", rec.get("stage_index", 0))
    rec["evidence_list"] = merged_evidence
    rec["evidence_gaps"] = gaps
    rec["history"] = result.get("history", rec.get("history", []))
    rec["report"] = result.get("report")
    rec["updated_at"] = store.now()
    store.save_state(state)
    result["evidence_list"] = merged_evidence
    result["evidence_gaps"] = gaps
    result["review_status"] = rec.get("review_status")
    result["penalty_revoked"] = rec.get("penalty_revoked", False)
    result["evidence_files"] = rec.get("evidence_files", [])
    result["review_result"] = rec.get("review_result", "")
    db.log_audit(session.get("display_name", "商家"), "申诉对话", "appeal", appeal_id, {"stage": rec["stage"]})
    return result


@router.post("/appeals/{appeal_id}/evidence")
async def appeals_evidence(appeal_id: str, request: Request, session: dict = Depends(require_merchant)):
    state = store.get_state()
    rec = (state.get("appeals") or {}).get(appeal_id)
    if not rec:
        raise HTTPException(status_code=404, detail="申诉记录不存在")
    if rec.get("merchant_id") != session["merchant_id"] or rec.get("tenant_id") != session["tenant_id"]:
        raise HTTPException(status_code=403, detail="无权访问其他商家申诉")
    form = await request.form()
    uploaded = []
    errors = []
    for key, value in form.multi_items():
        if isinstance(value, StarletteUploadFile) and value.filename:
            content = await value.read()
            ok, reason, _ext = _validate_upload(value.filename, content)
            if not ok:
                errors.append(f"{value.filename}: {reason}")
                continue
            rel_path = _save_bytes(session["tenant_id"], session["merchant_id"], f"appeals/{appeal_id}", f"{key}_{value.filename}", content)
            label = str(key) if str(key) and str(key) not in ("file", "evidence") else "证据文件"
            uploaded.append({
                "doc": label,
                "name": value.filename,
                "size": len(content),
                "content_type": value.content_type or "",
                "path": rel_path,
                "uploaded_at": store.now(),
            })
    if errors:
        raise HTTPException(status_code=400, detail="；".join(errors))
    if not uploaded:
        raise HTTPException(status_code=400, detail="请至少上传一个证据文件")
    rec["evidence_files"] = list(rec.get("evidence_files") or []) + uploaded
    ev_list = list(rec.get("evidence_list") or [])
    for meta in uploaded:
        doc_label = meta.get("doc")
        if doc_label and doc_label not in ev_list:
            ev_list.append(doc_label)
    rec["evidence_list"] = ev_list
    rec["evidence_gaps"] = [x for x in rec.get("required_evidence", []) if x not in ev_list]
    rec["review_status"] = "pending_review"
    rec["updated_at"] = store.now()
    store.save_state(state)
    db.log_audit(session.get("display_name", "商家"), "上传申诉证据", "appeal", appeal_id, {"files": [u["name"] for u in uploaded]})
    return {
        "appeal_id": appeal_id,
        "evidence_files": rec["evidence_files"],
        "evidence_list": ev_list,
        "evidence_gaps": rec["evidence_gaps"],
        "review_status": rec["review_status"],
        "penalty_revoked": rec.get("penalty_revoked", False),
        "review_result": rec.get("review_result", ""),
    }


@router.get("/appeals/cases")
async def appeal_cases(session: dict = Depends(get_session)):
    if session.get("role") == "merchant":
        cases = [c for c in APPEAL_CASES if c["tenant_id"] == session.get("tenant_id") and c["merchant_id"] == session.get("merchant_id")]
    else:
        cases = APPEAL_CASES
    return {"items": cases}
