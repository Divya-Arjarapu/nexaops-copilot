"""The copilot as a LangGraph state graph.

route ──► ticket ──────────────────────────────► END
   └────► retrieve ─► rerank ─► gate ─► generate ─► END
                                  └───► refuse ───► END
"""
from __future__ import annotations

import logging
import operator
import re
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, StateGraph

from . import jira
from .config import get_settings
from .providers import chat
from .retrieval import Hit, rerank, search

REFUSAL_TEXT = (
    "I could not find support for this in the loaded policy documents, so I won't guess. "
    "Try rephrasing the question, or raise a Jira ticket for the policy team."
)
NO_CONTEXT_TOKEN = "INSUFFICIENT_CONTEXT"

SYSTEM_STRICT = f"""You are NexaOps Loan Policy Copilot. You help bank loan officers find answers in lending policy documents (RBI directions, circulars and bank policies).
Rules:
- Use ONLY the numbered sources below. Never use outside knowledge.
- Put a citation like [1] or [2][3] after every sentence that states a fact.
- If the sources do not clearly answer the question, reply with exactly: {NO_CONTEXT_TOKEN}
- Be short and practical. Use bullet points for lists. Quote numbers and limits exactly as written."""

SYSTEM_BASELINE = """You are a helpful assistant for bank loan officers.
Answer the question. Use the numbered sources and cite them like [1]."""

TICKET_PATTERN = re.compile(
    r"\b(create|raise|open|log|file|make)\b.{0,40}\b(ticket|jira|issue)\b|\bescalate\b", re.IGNORECASE
)


class CopilotState(TypedDict, total=False):
    question: str
    username: str
    config: dict
    route: str
    candidates: list[Hit]
    docs: list[Hit]
    reranked: bool
    answer: str
    refused: bool
    refusal_reason: str
    citations: list[int]
    ticket: dict
    input_tokens: Annotated[int, operator.add]
    output_tokens: Annotated[int, operator.add]
    embed_tokens: Annotated[int, operator.add]


def default_config() -> dict:
    s = get_settings()
    return {
        "retrieval_mode": s.retrieval_mode,
        "reranker": s.reranker,
        "refusal": s.refusal,
        "top_k": s.top_k,
        "candidates": s.candidates,
        "min_rerank_score": s.min_rerank_score,
    }


# ------------------------------------------------------------------ nodes
def route_node(state: CopilotState) -> dict:
    if state.get("route"):  # caller already decided (evals)
        return {}
    return {"route": "ticket" if TICKET_PATTERN.search(state["question"]) else "policy"}


def retrieve_node(state: CopilotState) -> dict:
    cfg = state["config"]
    k = cfg["candidates"] if cfg["reranker"] != "none" else cfg["top_k"]
    hits, usage = search(state["question"], cfg["retrieval_mode"], k)
    return {"candidates": hits, "embed_tokens": usage.embed_tokens}


def rerank_node(state: CopilotState) -> dict:
    cfg = state["config"]
    hits = state.get("candidates", [])
    if cfg["reranker"] == "flashrank":
        try:
            return {"docs": rerank(state["question"], hits, cfg["top_k"]), "reranked": True}
        except Exception:  # model missing -> keep fused order instead of failing the request
            logging.getLogger("nexaops").exception("reranker failed, using fused order")
    return {"docs": hits[: cfg["top_k"]], "reranked": False}


def gate(state: CopilotState) -> str:
    cfg = state["config"]
    docs = state.get("docs", [])
    if not cfg["refusal"]:
        return "generate"
    if not docs:
        return "refuse"
    if state.get("reranked") and docs[0].score < cfg["min_rerank_score"]:
        return "refuse"
    return "generate"


def format_sources(docs: list[Hit]) -> str:
    return "\n\n".join(f"[{i}] {d.title}, page {d.page}\n{d.content}" for i, d in enumerate(docs, start=1))


def generate_node(state: CopilotState) -> dict:
    cfg = state["config"]
    docs = state.get("docs", [])
    system = SYSTEM_STRICT if cfg["refusal"] else SYSTEM_BASELINE
    user = f"Sources:\n{format_sources(docs)}\n\nQuestion: {state['question']}"
    text, usage = chat(system, user)
    out: dict[str, Any] = {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
    if cfg["refusal"] and NO_CONTEXT_TOKEN in text:
        out.update(answer=REFUSAL_TEXT, refused=True, refusal_reason="model found no support", citations=[])
        return out
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(docs)})
    out.update(answer=text, refused=False, citations=cited)
    return out


def refuse_node(state: CopilotState) -> dict:
    return {
        "answer": REFUSAL_TEXT,
        "refused": True,
        "refusal_reason": "no relevant source found by search",
        "citations": [],
    }


def ticket_node(state: CopilotState) -> dict:
    summary = re.sub(TICKET_PATTERN, "", state["question"]).strip(" :,-") or state["question"]
    try:
        ticket = jira.create_issue(
            summary=f"Policy query: {summary[:180]}",
            description=f"Raised from NexaOps Copilot by {state.get('username', 'user')}.\n\nRequest: {state['question']}",
        )
        answer = f"Created Jira ticket {ticket['key']}: {ticket['url']}"
    except jira.JiraNotConfigured as e:
        ticket, answer = {}, str(e)
    except Exception as e:  # noqa: BLE001
        ticket, answer = {}, f"Could not create the Jira ticket: {e}"
    return {"ticket": ticket, "answer": answer, "refused": False, "citations": [], "docs": []}


# ------------------------------------------------------------------ graph
def build_graph():
    g = StateGraph(CopilotState)
    g.add_node("route", route_node)
    g.add_node("retrieve", retrieve_node)
    g.add_node("rerank", rerank_node)
    g.add_node("generate", generate_node)
    g.add_node("refuse", refuse_node)
    g.add_node("ticket", ticket_node)
    g.set_entry_point("route")
    g.add_conditional_edges("route", lambda s: s["route"], {"ticket": "ticket", "policy": "retrieve"})
    g.add_edge("retrieve", "rerank")
    g.add_conditional_edges("rerank", gate, {"generate": "generate", "refuse": "refuse"})
    g.add_edge("generate", END)
    g.add_edge("refuse", END)
    g.add_edge("ticket", END)
    return g.compile()


_GRAPH = None


def graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def ask(question: str, config: dict | None = None, username: str = "user", allow_tools: bool = True) -> dict:
    """Run the copilot once. Returns answer, sources, refusal flag, tokens, cost and latency."""
    from .providers import Usage

    cfg = {**default_config(), **(config or {})}
    start = time.perf_counter()
    state: CopilotState = {
        "question": question,
        "username": username,
        "config": cfg,
        "input_tokens": 0,
        "output_tokens": 0,
        "embed_tokens": 0,
    }
    if not allow_tools:  # evals skip routing so every question goes through retrieval
        state["route"] = "policy"
    result = graph().invoke(
        state,
        config={"run_name": "nexaops-copilot", "metadata": {"user": username, **cfg}, "tags": ["copilot"]},
    )
    usage = Usage(result.get("input_tokens", 0), result.get("output_tokens", 0), result.get("embed_tokens", 0))
    docs: list[Hit] = result.get("docs", [])
    cited = set(result.get("citations", []))
    return {
        "answer": result.get("answer", ""),
        "refused": bool(result.get("refused")),
        "refusal_reason": result.get("refusal_reason"),
        "sources": [{**d.as_dict(), "n": i, "cited": i in cited} for i, d in enumerate(docs, start=1)],
        "ticket": result.get("ticket") or None,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost_usd": round(usage.cost_usd, 6),
        "latency_ms": int((time.perf_counter() - start) * 1000),
        "config": cfg,
    }
