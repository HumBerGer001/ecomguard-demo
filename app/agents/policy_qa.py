from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from app import faq
from app.config import settings
from app.llm import chat_text


class QAState(TypedDict, total=False):
    question: str
    normalized: str
    matched: bool
    answer: str
    source: str
    mode: str
    disclaimer: str


async def lookup_node(state: QAState) -> dict:
    question = state.get("question", "").strip()
    item = faq.lookup(question)
    if item:
        return {
            "question": question,
            "normalized": faq.normalize(question),
            "matched": True,
            "answer": item["answer"],
            "source": item.get("source", "平台规则库"),
            "mode": "faq",
            "disclaimer": "",
        }
    return {
        "question": question,
        "normalized": faq.normalize(question),
        "matched": False,
    }


def route_after_lookup(state: QAState) -> str:
    return "hit" if state.get("matched") else "miss"


async def general_node(state: QAState) -> dict:
    question = state.get("question", "")
    system = (
        "你是文玩艺术品拍卖平台的合规助手。当前问题在平台规则问答库中没有精确匹配，"
        "请用简洁、专业的通用知识回答，并明确说明这只是通用回答，不代表平台规则原文，"
        "最终以平台最新规则或审核员答复为准。不要编造条款号。"
    )
    mock = (
        f"平台规则库暂未精确匹配到「{question}」。\n"
        "基于通用知识：建议先确认该商品所属类目的准入资质、拍品发布规范和宣传用语要求，"
        "如涉及具体处罚或申诉，请以平台最新规则和审核员答复为准。"
    )
    reply = await chat_text(system, question, mock=mock)
    return {
        "answer": reply,
        "source": "DeepSeek 通用回答" if settings.api_ready else "通用回答（演示模式）",
        "mode": "llm_general",
        "disclaimer": "平台规则库暂无精确匹配，以上为通用回答，最终以平台最新规则为准。",
    }


def build_graph():
    builder = StateGraph(QAState)
    builder.add_node("lookup_faq", lookup_node)
    builder.add_node("llm_general", general_node)
    builder.add_edge(START, "lookup_faq")
    builder.add_conditional_edges(
        "lookup_faq",
        route_after_lookup,
        {"hit": END, "miss": "llm_general"},
    )
    builder.add_edge("llm_general", END)
    return builder.compile()


_graph = build_graph()


async def ask(question: str) -> dict:
    result = await _graph.ainvoke({"question": question})
    return {
        "question": question,
        "answer": result.get("answer", ""),
        "source": result.get("source", ""),
        "matched": bool(result.get("matched", False)),
        "mode": result.get("mode", "faq"),
        "normalized": result.get("normalized", faq.normalize(question)),
        "disclaimer": result.get("disclaimer", ""),
    }
