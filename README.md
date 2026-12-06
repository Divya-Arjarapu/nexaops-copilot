# NexaOps Loan Policy Copilot

**Loan officers waste time searching long RBI circulars and lending policies.** NexaOps is an AI copilot that answers lending-policy questions in plain English, **only from the source documents, with page-level citations**, and says *"not in the documents"* instead of guessing. Every improvement is measured on a 50-question evaluation set.

> **Live demo:** `https://<your-static-web-app>.azurestaticapps.net` — login `recruiter` / `<demo password>`
> **Hosting cost:** ₹0 (Azure free tier + free plans), LLM cost ≈ $0.001 per question

![CI](https://github.com/<you>/<repo>/actions/workflows/backend.yml/badge.svg)

---

## What it does

- **Ask** — "Can a lender add penal charges to the interest rate?" → a short answer where every sentence cites `[1]`, `[2]`… Click a citation to see the exact passage and page.
- **Refuse** — if no document supports an answer, it refuses (no hallucinated policy).
- **Act** — "raise a ticket for the compliance team about …" → the LangGraph agent creates a **Jira** issue.
- **Expose as tools** — an **MCP server** lets other agents (Claude Desktop, IDE agents) search policies, ask cited questions and raise tickets.
- **Measure** — a built-in evaluation dashboard runs the test set against each configuration and shows before/after deltas.
- **Observe** — JSON logs to **Grafana Loki** with a ready dashboard (questions, refusal rate, cost, p95 latency, errors); full traces and eval experiments in **LangSmith**.

## Architecture

```mermaid
flowchart LR
  U[Loan officer / recruiter] --> W[React app<br/>Azure Static Web Apps]
  W -->|JWT| A[FastAPI<br/>Azure Container Apps]
  A --> G{{LangGraph agent}}
  G -->|route| T[Jira REST API]
  G --> R[Retrieve]
  R --> V[(Postgres + pgvector<br/>vector search)]
  R --> K[(Postgres full-text<br/>keyword search)]
  V & K --> F[RRF fusion]
  F --> X[FlashRank cross-encoder rerank]
  X --> Q{Enough evidence?}
  Q -->|no| N[Refuse]
  Q -->|yes| L[LLM: OpenAI / Azure OpenAI / Ollama]
  L --> C[Answer + citations]
  A --> M[MCP server /mcp]
  A -.logs.-> GL[Grafana Loki]
  G -.traces + experiments.-> LS[LangSmith]
```

## Tech stack

| Layer | Tools |
|---|---|
| Agent framework | LangGraph (state graph: route → retrieve → rerank → gate → generate / refuse / ticket) |
| AI model | OpenAI `gpt-5-mini` + `text-embedding-3-small`; switch to Azure OpenAI or local Ollama with one setting |
| Tool integration | MCP server (Streamable HTTP, bearer-token protected) |
| Backend | Python 3.12, FastAPI |
| Frontend | React 19 + Vite |
| Ticketing | Jira Cloud REST API v3 |
| Search | Postgres `tsvector` keyword search + pgvector HNSW vector search, Reciprocal Rank Fusion, FlashRank `ms-marco-MiniLM-L-12-v2` reranker |
| Monitoring & logs | Grafana Cloud (Loki logs + dashboard); Elasticsearch/Kibana optional for local runs; Prometheus `/metrics` |
| Database | PostgreSQL 16 + pgvector (Azure Database for PostgreSQL) |
| Evaluation | Custom eval harness (hit rate, faithfulness, accuracy, hallucination, refusal, cost, latency) logged to LangSmith experiments |
| Deployment | Docker, GitHub Actions (tests + image to GHCR), Azure Container Apps, Azure Static Web Apps |

## Evaluation results

50 questions: 40 generated from random document passages (then reviewed by hand) + 10 that the documents cannot answer and the copilot must refuse. Judge: LLM grader with the source passages and reference answer.

<!-- Paste the table from the app: Evaluation → "Copy as Markdown table" -->
| Metric | 1-baseline-vector | 2-hybrid-search | 3-hybrid-rerank | 4-rerank-refusal |
|---|---|---|---|---|
| Retrieval hit rate | – | – | – | – |
| Faithfulness | – | – | – | – |
| Answer accuracy | – | – | – | – |
| Hallucination rate | – | – | – | – |
| Refuses unanswerable | – | – | – | – |
| Wrong refusals | – | – | – | – |
| Cost / query | – | – | – | – |
| p95 latency | – | – | – | – |

**How each metric is computed**

- **Retrieval hit rate** — share of answerable questions where the passage the question was written from appears in the top-5 sources.
- **Faithfulness** — share of the answer's claims supported by the retrieved sources (LLM judge), averaged over answered questions.
- **Answer accuracy** — answer matches the reference answer's key facts (LLM judge); a refusal counts as wrong.
- **Hallucination rate** — answered an unanswerable question, or answered with faithfulness below 0.5.
- **Refuses unanswerable / wrong refusals** — refusal behaviour on the 10 should-refuse vs the 40 answerable questions.
- **Cost / query** — real token usage × model price (generation + query embedding; judge cost reported separately).

## Design decisions (and trade-offs)

- **Hybrid search with RRF**: policy questions mix exact terms ("KFS", "penal charges", "Rs 2 lakh") with paraphrases. Keyword search catches exact terms, vectors catch meaning; RRF merges ranks without tuning score scales.
- **Reranker inside the container**: FlashRank's small cross-encoder runs on CPU inside the API container and costs nothing per query. A hosted reranker would be more accurate but adds a paid dependency.
- **Two-layer refusal**: (1) if the best reranked passage scores below `MIN_RERANK_SCORE`, refuse *without* calling the LLM (saves cost); (2) otherwise the prompt requires the model to reply `INSUFFICIENT_CONTEXT` when the sources don't answer. Tune the threshold using the eval set.
- **Provider switch**: one env var picks OpenAI, Azure OpenAI or Ollama, so the same code runs in the cloud and fully offline on a laptop.
- **Logs as the metrics source in the cloud**: Container Apps scale to zero; scraping `/metrics` would keep the app awake. Grafana panels are LogQL over structured logs, so idle time costs nothing.
- **Tests without API keys**: a deterministic fake provider lets CI run the full pipeline (ingest → hybrid search → agent → eval → MCP) against real Postgres + pgvector on every push.

## Run it

- **Cloud (₹0):** follow [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md) — all steps are done in web pages.
- **Local:** copy `backend/.env.example` to `backend/.env`, fill it in, then `docker compose up` (add `--profile elk` for Elasticsearch + Kibana logs). Open http://localhost:5173.

## Project structure

```
backend/app/
  agent.py         LangGraph graph: route, retrieve, rerank, gate, generate, refuse, ticket
  retrieval.py     vector, keyword, RRF fusion, FlashRank rerank
  ingest.py        PDF → page text → overlapping chunks → embeddings
  providers.py     OpenAI / Azure OpenAI / Ollama / fake switch + cost tracking
  evals.py         test-set generation, scoring, before/after runs, LangSmith upload
  mcp_server.py    MCP tools: search_policies, ask_policy_copilot, create_jira_ticket
  jira.py          Jira Cloud REST client
  observability.py Loki/Elasticsearch log shipping, Prometheus metrics
  auth.py          JWT login, admin and demo roles, demo daily limit
backend/tests/     end-to-end tests (real Postgres + pgvector, fake models)
frontend/src/      React app: chat with citations, documents, evaluation dashboard
monitoring/        Grafana dashboard (import JSON)
```
