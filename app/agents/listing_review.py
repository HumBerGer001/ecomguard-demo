import uuid
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from app.categories import LISTING_REQUIRED
from app.llm import chat_json

DIMENSIONS = [
    {"key": "category", "name": "类目与属性匹配", "weight": 0.20},
    {"key": "title", "name": "标题规范", "weight": 0.15},
    {"key": "promotion", "name": "宣传合规", "weight": 0.25},
    {"key": "image", "name": "图片合规", "weight": 0.15},
    {"key": "consistency", "name": "详情与证书一致性", "weight": 0.15},
    {"key": "qualification", "name": "拍品关联资质完整性", "weight": 0.10},
]
DIM_NAMES = [d["name"] for d in DIMENSIONS]
WEIGHT_BY_NAME = {d["name"]: d["weight"] for d in DIMENSIONS}

CATEGORY_REQUIRED = LISTING_REQUIRED

ABSOLUTE_WORDS = ["最", "第一", "顶级", "国家级", "极致", "绝对", "100%", "唯一", "首选", "万能"]
PROMOTION_WORDS = ["保值", "升值", "稳赚", "包赚", "投资回报", "包真", "保真", "假一赔十", "根治", "治疗", "疗效", "特效", "增强免疫力", "抗癌", "降血压", "降血糖", "纯天然"]


class ListingState(TypedDict, total=False):
    listing: dict
    rule_hits: list
    rule_scores: dict
    llm_result: dict
    dimension_scores: list
    weighted_score: float
    issues: list
    decision: str
    confidence: float
    summary: str


def _locate(text: str, keyword: str) -> str:
    idx = text.find(keyword)
    if idx == -1:
        return "全文"
    return f"第 {idx + 1} 字"


def _make_issue(dimension: str, priority: str, description: str, location: str, evidence: str, rule: str, suggestion: str, issue_type: str = "content") -> dict:
    return {
        "priority": priority,
        "dimension": dimension,
        "description": description,
        "location": location,
        "evidence": evidence,
        "rule": rule,
        "suggestion": suggestion,
        "type": issue_type,
    }


def rule_check_node(state: ListingState) -> dict:
    listing = state.get("listing", {})
    title = str(listing.get("title", ""))
    desc = str(listing.get("description", ""))
    category = str(listing.get("category", ""))
    quals = listing.get("qualifications") or []
    price = listing.get("price", 0)

    issues: list[dict] = []

    for kw in ABSOLUTE_WORDS:
        if kw in title:
            issues.append(_make_issue(
                "标题规范", "high" if kw in ("最", "第一", "顶级", "国家级", "100%", "绝对") else "medium",
                f"拍品标题包含绝对化用语「{kw}」", _locate(title, kw), title,
                "《广告法》第9条 / 《商品发布规范》第4条", f"删除或替换「{kw}」等绝对化表述",
            ))
        if kw in desc:
            issues.append(_make_issue(
                "宣传合规", "high" if kw in ("最", "第一", "顶级", "国家级", "100%", "绝对") else "medium",
                f"拍品详情包含绝对化用语「{kw}」", _locate(desc, kw), desc[:80],
                "《广告法》第9条 / 《商品发布规范》第4条", f"删除或替换「{kw}」等绝对化表述",
            ))

    for kw in PROMOTION_WORDS:
        if kw in title:
            issues.append(_make_issue(
                "宣传合规", "high" if kw in ("根治", "治疗", "抗癌", "保值", "升值", "包真", "保真", "假一赔十") else "medium",
                f"拍品标题包含违规宣传用语「{kw}」", _locate(title, kw), title,
                "《违规行为及处理》第4条", f"删除「{kw}」等承诺性或功效性表述，改为客观描述",
            ))
        if kw in desc:
            issues.append(_make_issue(
                "宣传合规", "high" if kw in ("根治", "治疗", "抗癌", "保值", "升值", "包真", "保真", "假一赔十") else "medium",
                f"拍品详情包含违规宣传用语「{kw}」", _locate(desc, kw), desc[:80],
                "《违规行为及处理》第4条", f"删除「{kw}」等承诺性或功效性表述，改为客观描述",
            ))

    for req in CATEGORY_REQUIRED.get(category, []):
        if req not in quals:
            issues.append(_make_issue(
                "拍品关联资质完整性", "high",
                f"缺少类目要求的资质：{req}", "资质附件", "未上传",
                "《类目准入标准》", f"补充上传{req}或完成相应准入条件", issue_type="missing_qualification",
            ))

    if len(title) < 5 or len(title) > 60:
        issues.append(_make_issue(
            "标题规范", "medium", f"拍品标题长度异常（{len(title)} 字），建议控制在 5～60 字",
            "标题", title[:60], "《商品发布规范》第4条", "精简或补充标题信息",
        ))

    if not price or float(price) <= 0:
        issues.append(_make_issue(
            "类目与属性匹配", "high", "拍品价格缺失或小于等于 0", "价格字段", str(price),
            "《商品发布规范》第3条", "填写正确的拍品价格",
        ))

    if len(desc.strip()) < 10:
        issues.append(_make_issue(
            "详情与证书一致性", "medium", "拍品详情描述过短，无法核对与证书/实物的信息一致性",
            "详情", desc[:80], "《商品发布规范》第7条", "补充材质、尺寸、瑕疵、证书信息等客观描述",
        ))

    rule_scores = {name: 100 for name in DIM_NAMES}
    for issue in issues:
        dim = issue["dimension"]
        penalty = 25 if issue["priority"] == "high" else 12 if issue["priority"] == "medium" else 5
        rule_scores[dim] = max(30, rule_scores.get(dim, 100) - penalty)

    return {"rule_hits": issues, "rule_scores": rule_scores}


DIM_ALIASES = {
    "类目属性": "类目与属性匹配",
    "类目与属性": "类目与属性匹配",
    "类目与属性匹配": "类目与属性匹配",
    "标题规范": "标题规范",
    "宣传合规": "宣传合规",
    "图片合规": "图片合规",
    "详情与证书一致性": "详情与证书一致性",
    "详情一致性": "详情与证书一致性",
    "资质完整性": "拍品关联资质完整性",
    "拍品关联资质完整性": "拍品关联资质完整性",
}


def _normalize_llm_issue(issue: dict) -> dict | None:
    if not isinstance(issue, dict):
        return None
    desc = str(issue.get("description") or "").strip()
    if not desc:
        return None
    dim_raw = str(issue.get("dimension") or "").strip()
    dimension = DIM_ALIASES.get(dim_raw)
    if dimension not in DIM_NAMES:
        return None
    priority_raw = str(issue.get("priority") or "medium").strip().lower()
    if priority_raw in ("高", "high", "严重"):
        priority = "medium"  # LLM 语义问题作为建议项，风险等级最高按中风险展示
    elif priority_raw in ("中", "medium", "低风险"):
        priority = "medium"
    else:
        priority = "low"
    return _make_issue(
        dimension,
        priority,
        desc,
        str(issue.get("location") or "全文"),
        str(issue.get("evidence") or ""),
        str(issue.get("rule") or "《商品发布规范》"),
        str(issue.get("suggestion") or "请结合原文核查并修改"),
    )


async def llm_review_node(state: ListingState) -> dict:
    listing = state.get("listing", {})
    rule_scores = state.get("rule_scores") or {name: 100 for name in DIM_NAMES}
    title = str(listing.get("title", ""))
    desc = str(listing.get("description", ""))
    category = str(listing.get("category", ""))
    quals = listing.get("qualifications") or []

    semantic_issues: list[dict] = []
    if "野生" in title or "野生" in desc:
        semantic_issues.append(_make_issue(
            "宣传合规", "medium", "描述中使用「野生」等需要证明材料的主张，需核实来源证明",
            _locate(title if "野生" in title else desc, "野生"), (title if "野生" in title else desc)[:80],
            "《广告法》第11条", "补充来源证明或删除「野生」表述",
        ))
    if "正品" in desc or "专柜" in desc:
        semantic_issues.append(_make_issue(
            "宣传合规", "medium", "使用「专柜正品」等表述需提供品牌授权或进货凭证",
            _locate(desc, "正品" if "正品" in desc else "专柜"), desc[:80],
            "《违规行为及处理》第4条", "补充品牌授权或进货凭证，或改为客观描述",
        ))

    llm_scores = dict(rule_scores)
    for issue in semantic_issues:
        dim = issue["dimension"]
        penalty = 12 if issue["priority"] == "medium" else 5
        llm_scores[dim] = max(30, llm_scores.get(dim, 100) - penalty)

    mock = {
        "dimension_scores": llm_scores,
        "issues": semantic_issues,
        "summary": "语义审查完成：重点核查了宣传合规、详情一致性和证书相关描述。",
    }
    system = (
        "你是文玩拍卖平台的拍品合规审查员。请根据拍品标题、类目、详情和已提供资质，"
        "从类目属性、标题规范、宣传合规、图片合规、详情与证书一致性、拍品关联资质完整性六个维度审查，"
        "只输出 JSON：{\"dimension_scores\": {维度名: 0-100 分}, \"issues\": [...], \"summary\": \"...\"}。"
        "issues 每项含 priority/dimension/description/location/evidence/rule/suggestion。"
        "注意：本次是文本审查，未提供图片时不要因为缺少图片本身判定高风险，最多在建议中提示补充图片；"
        "已提供的资质不要判为缺失；不要编造规则条款号；dimension 必须使用上述六个维度名之一。"
    )
    user = f"类目：{category}\n标题：{title}\n详情：{desc}\n已提供资质：{'、'.join(quals) if quals else '无'}"
    result = await chat_json(system, user, mock)
    if not isinstance(result, dict):
        result = mock
    raw_issues = result.get("issues") if isinstance(result.get("issues"), list) else []
    normalized_issues = [x for x in (_normalize_llm_issue(i) for i in raw_issues) if x]
    result["issues"] = normalized_issues or semantic_issues
    raw_scores = result.get("dimension_scores") if isinstance(result.get("dimension_scores"), dict) else {}
    norm_scores: dict[str, float] = {}
    for k, v in raw_scores.items():
        name = DIM_ALIASES.get(str(k).strip(), str(k).strip())
        if name in DIM_NAMES:
            try:
                norm_scores[name] = max(0.0, min(100.0, float(v)))
            except Exception:
                pass
    result["dimension_scores"] = norm_scores or llm_scores
    result.setdefault("summary", mock["summary"])
    if not isinstance(result.get("summary"), str) or not result["summary"].strip():
        result["summary"] = mock["summary"]
    return {"llm_result": result}


def aggregate_node(state: ListingState) -> dict:
    rule_hits = state.get("rule_hits") or []
    rule_scores = state.get("rule_scores") or {name: 100 for name in DIM_NAMES}
    llm_result = state.get("llm_result") or {}
    llm_issues = llm_result.get("issues") or []
    llm_scores = llm_result.get("dimension_scores") or {}

    issues: list[dict] = []
    seen = set()
    for issue in [*rule_hits, *llm_issues]:
        if not isinstance(issue, dict):
            continue
        key = (issue.get("dimension"), issue.get("description"), issue.get("location"))
        if key in seen:
            continue
        seen.add(key)
        issues.append(issue)

    dimension_scores = []
    for dim in DIMENSIONS:
        name = dim["name"]
        r_score = float(rule_scores.get(name, 100))
        l_score = float(llm_scores.get(name, r_score))
        l_score = max(0.0, min(100.0, l_score))
        score = round(0.6 * r_score + 0.4 * l_score)
        dimension_scores.append({
            "key": dim["key"],
            "name": name,
            "weight": dim["weight"],
            "score": max(0, min(100, score)),
        })

    weighted_score = round(sum(d["score"] * d["weight"] for d in dimension_scores), 1)

    high_count = sum(1 for i in issues if i.get("priority") == "high")
    missing_qual = any(i.get("type") == "missing_qualification" for i in issues)
    if missing_qual:
        decision = "manual"
    elif high_count >= 2:
        decision = "reject"
    elif high_count == 1:
        decision = "reject" if weighted_score < 75 else "manual"
    elif weighted_score >= 85:
        decision = "pass"
    elif weighted_score >= 70:
        decision = "manual"
    else:
        decision = "reject"

    confidence = {"pass": 0.93, "manual": 0.78, "reject": 0.91}.get(decision, 0.8)
    label = {"pass": "通过", "manual": "转人工", "reject": "驳回"}.get(decision, decision)
    summary = (
        f"共发现 {len(issues)} 项问题，其中高风险 {high_count} 项；"
        f"六维加权得分 {weighted_score} 分，审查结论：{label}。"
        + (f" {llm_result.get('summary', '')}" if llm_result.get("summary") else "")
    )

    return {
        "issues": issues,
        "dimension_scores": dimension_scores,
        "weighted_score": weighted_score,
        "decision": decision,
        "confidence": confidence,
        "summary": summary.strip(),
    }


def build_graph():
    builder = StateGraph(ListingState)
    builder.add_node("rule_check", rule_check_node)
    builder.add_node("llm_review", llm_review_node)
    builder.add_node("aggregate", aggregate_node)
    builder.add_edge(START, "rule_check")
    builder.add_edge("rule_check", "llm_review")
    builder.add_edge("llm_review", "aggregate")
    builder.add_edge("aggregate", END)
    return builder.compile()


_graph = build_graph()


async def review_listing(listing: dict) -> dict:
    review_id = "LR-" + uuid.uuid4().hex[:8].upper()
    result = await _graph.ainvoke({"listing": listing})
    return {
        "review_id": review_id,
        "listing": listing,
        "dimension_scores": result.get("dimension_scores", []),
        "weighted_score": result.get("weighted_score", 0),
        "issues": result.get("issues", []),
        "decision": result.get("decision", "manual"),
        "decision_label": {"pass": "通过", "manual": "转人工", "reject": "驳回"}.get(result.get("decision", "manual"), "转人工"),
        "confidence": result.get("confidence", 0.8),
        "summary": result.get("summary", ""),
    }
