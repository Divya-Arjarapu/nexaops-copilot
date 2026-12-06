"""Provider switch: one place that decides which LLM and embedding model we call.

LLM_PROVIDER=openai  -> OpenAI API (default, used in the cloud)
LLM_PROVIDER=azure   -> Azure OpenAI
LLM_PROVIDER=ollama  -> Ollama on your own computer (free, local only)
LLM_PROVIDER=fake    -> deterministic fake models for automated tests (no API key needed)
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache

from .config import get_settings


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    embed_tokens: int = 0
    calls: list[str] = field(default_factory=list)

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.embed_tokens += other.embed_tokens
        self.calls += other.calls

    @property
    def cost_usd(self) -> float:
        s = get_settings()
        if s.llm_provider in ("ollama", "fake"):
            return 0.0
        return (
            self.input_tokens * s.price_input_per_m
            + self.output_tokens * s.price_output_per_m
            + self.embed_tokens * s.price_embed_per_m
        ) / 1_000_000


# ---------------------------------------------------------------- chat models
@lru_cache
def _chat_model():
    s = get_settings()
    if s.llm_provider == "openai":
        from langchain_openai import ChatOpenAI

        kwargs = {"model": s.openai_chat_model, "api_key": s.openai_api_key, "timeout": 60, "max_retries": 2}
        if s.openai_reasoning_effort:
            kwargs["reasoning_effort"] = s.openai_reasoning_effort
        return ChatOpenAI(**kwargs)
    if s.llm_provider == "azure":
        from langchain_openai import AzureChatOpenAI

        return AzureChatOpenAI(
            azure_endpoint=s.azure_openai_endpoint,
            api_key=s.azure_openai_api_key,
            api_version=s.azure_openai_api_version,
            azure_deployment=s.azure_openai_chat_deployment,
            timeout=60,
            max_retries=2,
        )
    if s.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=s.ollama_chat_model, base_url=s.ollama_base_url, temperature=0)
    if s.llm_provider == "fake":
        return None
    raise ValueError(f"Unknown LLM_PROVIDER: {s.llm_provider}")


def chat(system: str, user: str) -> tuple[str, Usage]:
    """Send one system + user message, return (text, token usage)."""
    s = get_settings()
    if s.llm_provider == "fake":
        return _fake_chat(system, user), Usage(len(user) // 4, 50, calls=["chat"])
    from langchain_core.messages import HumanMessage, SystemMessage

    msg = _chat_model().invoke([SystemMessage(content=system), HumanMessage(content=user)])
    meta = getattr(msg, "usage_metadata", None) or {}
    usage = Usage(meta.get("input_tokens", 0), meta.get("output_tokens", 0), calls=["chat"])
    text = msg.content if isinstance(msg.content, str) else "".join(
        part.get("text", "") for part in msg.content if isinstance(part, dict)
    )
    return text.strip(), usage


# ---------------------------------------------------------------- embeddings
@lru_cache
def _embed_model():
    s = get_settings()
    if s.llm_provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(model=s.openai_embed_model, api_key=s.openai_api_key)
    if s.llm_provider == "azure":
        from langchain_openai import AzureOpenAIEmbeddings

        return AzureOpenAIEmbeddings(
            azure_endpoint=s.azure_openai_endpoint,
            api_key=s.azure_openai_api_key,
            api_version=s.azure_openai_api_version,
            azure_deployment=s.azure_openai_embed_deployment,
        )
    if s.llm_provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(model=s.ollama_embed_model, base_url=s.ollama_base_url)
    return None


def embed(texts: list[str]) -> tuple[list[list[float]], Usage]:
    s = get_settings()
    usage = Usage(embed_tokens=sum(len(t) for t in texts) // 4, calls=["embed"])
    if s.llm_provider == "fake":
        return [_fake_embed(t, s.embed_dim) for t in texts], usage
    vectors = _embed_model().embed_documents(texts)
    if vectors and len(vectors[0]) != s.embed_dim:
        raise ValueError(
            f"Embedding size is {len(vectors[0])} but EMBED_DIM is {s.embed_dim}. "
            "Set EMBED_DIM to match your embedding model and recreate the database tables."
        )
    return vectors, usage


# ---------------------------------------------------------------- fake models (tests)
_WORD = re.compile(r"[a-z0-9]+")


def _fake_embed(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    for word in _WORD.findall(text.lower()):
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _fake_chat(system: str, user: str) -> str:
    if "JSON" in system and "faithfulness" in system:
        return '{"faithfulness": 1.0, "correct": true}'
    if "JSON" in system and "question" in system:
        first = user.split("\n")[-1][:80]
        return '{"question": "What does the policy say about ' + first.replace('"', "") + '?", "answer": "See source."}'
    match = re.search(r"\[1\][^\n]*\n(.+)", user)
    snippet = match.group(1)[:200] if match else "No context."
    return f"{snippet} [1]"
