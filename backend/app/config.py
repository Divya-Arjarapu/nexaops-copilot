"""All settings come from environment variables (set them in Azure portal -> Container App -> Environment variables)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Database (Postgres + pgvector) ---
    database_url: str = "postgresql://postgres:postgres@localhost:5432/nexaops"

    # --- AI provider switch: openai | azure | ollama | fake (fake = tests only) ---
    llm_provider: str = "openai"
    embed_dim: int = 1536  # 1536 for OpenAI text-embedding-3-small, 768 for Ollama nomic-embed-text

    openai_api_key: str = ""
    openai_chat_model: str = "gpt-5-mini"
    openai_embed_model: str = "text-embedding-3-small"
    openai_reasoning_effort: str = ""  # e.g. "low"; empty = model default

    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_chat_deployment: str = ""
    azure_openai_embed_deployment: str = ""

    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "llama3.1"
    ollama_embed_model: str = "nomic-embed-text"

    # Price per 1M tokens (USD) of the chat model, used to report cost per query
    price_input_per_m: float = 0.25
    price_output_per_m: float = 2.00
    price_embed_per_m: float = 0.02

    # --- Retrieval defaults (production config). Evals override these per run. ---
    retrieval_mode: str = "hybrid"  # vector | keyword | hybrid
    reranker: str = "flashrank"  # none | flashrank
    refusal: bool = True
    top_k: int = 5
    candidates: int = 20
    min_rerank_score: float = 0.05  # below this, refuse without calling the LLM
    flashrank_model: str = "ms-marco-MiniLM-L-12-v2"
    flashrank_cache: str = "/opt/flashrank"

    # --- Login ---
    jwt_secret: str = "change-me"
    admin_username: str = "admin"
    admin_password: str = "change-me"
    demo_username: str = "recruiter"
    demo_password: str = ""  # empty = demo login disabled
    demo_daily_limit: int = 40  # questions per day for the demo user (protects your API budget)

    # --- Jira ---
    jira_base_url: str = ""  # https://your-site.atlassian.net
    jira_email: str = ""
    jira_api_token: str = ""
    jira_project_key: str = ""
    jira_issue_type: str = "Task"

    # --- MCP server (empty token = MCP endpoint switched off) ---
    mcp_token: str = ""

    # --- Grafana Cloud ---
    loki_url: str = ""  # https://logs-prod-XXX.grafana.net/loki/api/v1/push
    loki_user: str = ""
    loki_token: str = ""
    metrics_user: str = "grafana"
    metrics_password: str = ""  # empty = /metrics is open (local only)

    # --- Optional local Elasticsearch log sink (docker-compose "elk" profile) ---
    elasticsearch_url: str = ""

    cors_origins: str = "*"
    upload_dir: str = "/tmp/nexaops-uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
