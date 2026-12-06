"""End-to-end tests with a real Postgres + pgvector and fake AI models (no API key needed).
Run in CI by GitHub Actions on every push."""
import os
import time

os.environ.setdefault("LLM_PROVIDER", "fake")
os.environ.setdefault("EMBED_DIM", "256")
os.environ.setdefault("RERANKER", "none")
os.environ.setdefault("ADMIN_PASSWORD", "test-pass")
os.environ.setdefault("JWT_SECRET", "test-secret-that-is-long-enough-for-hs256-ok")
os.environ.setdefault("DEMO_PASSWORD", "demo-pass")
os.environ.setdefault("MCP_TOKEN", "mcp-test")
os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/nexaops_test")

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.retrieval import Hit, rrf_fuse

POLICY_PAGES = [
    "Fair Practices Code for Lenders. Loan application forms shall include information about the fees and charges "
    "payable for processing. The lender shall convey the sanction of the loan in writing, including the annual "
    "rate of interest and method of application. Loan applications for small borrowers up to Rs 2 lakh should be "
    "disposed of within a reasonable time and the lender must give an acknowledgement for all loan applications.",
    "Penal charges. Lenders shall not levy penal interest; any penalty for non-compliance of material terms shall be "
    "treated as penal charges and not added to the rate of interest. There shall be no capitalisation of penal "
    "charges. The quantum of penal charges shall be reasonable and commensurate with the non-compliance.",
    "Key Fact Statement. Regulated entities shall provide a Key Fact Statement (KFS) to all prospective borrowers "
    "for retail and MSME term loans. The KFS shall include the Annual Percentage Rate (APR) and the recovery and "
    "grievance redressal mechanism. The KFS shall be provided in a language understood by the borrower.",
]


@pytest.fixture(scope="module")
def client():
    admin = "postgresql://postgres:postgres@localhost:5432/postgres"
    with psycopg.connect(os.environ.get("ADMIN_DATABASE_URL", admin), autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS nexaops_test")
        conn.execute("CREATE DATABASE nexaops_test")
    from app.main import app

    with TestClient(app) as c:
        from app.ingest import ingest_pages

        ingest_pages("RBI Fair Practices Code (test)", POLICY_PAGES, source_url="https://rbi.org.in/test")
        yield c


def token(client, user="admin", pw="test-pass"):
    r = client.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_rrf_fuse_prefers_items_found_by_both():
    a, b, c = (Hit(i, 1, "t", 1, "x") for i in (1, 2, 3))
    fused = rrf_fuse([[a, b], [c, b]], k=3)
    assert fused[0].chunk_id == 2


def test_login_rejects_bad_password(client):
    assert client.post("/api/auth/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert client.get("/api/documents").status_code == 401


def test_hybrid_search_finds_penal_charges(client):
    from app.retrieval import search

    hits, _ = search("Can lenders capitalise penal charges?", "hybrid", 3)
    assert hits and hits[0].page == 2


def test_chat_returns_citations(client):
    r = client.post("/api/chat", json={"question": "What must a Key Fact Statement include?"}, headers=token(client))
    body = r.json()
    assert r.status_code == 200, body
    assert not body["refused"]
    assert any(s["cited"] for s in body["sources"])
    assert body["cost_usd"] == 0.0


def test_refuses_when_nothing_matches(client):
    from app.agent import ask

    # keyword-only search finds nothing for an unrelated question -> refusal without calling the LLM
    r = ask("zebra giraffe safari holiday", config={"retrieval_mode": "keyword", "reranker": "none", "refusal": True})
    assert r["refused"] and r["sources"] == []


def test_demo_user_cannot_upload_or_run_evals(client):
    h = token(client, "recruiter", "demo-pass")
    assert client.post("/api/evals/runs", json={"preset": "2-hybrid-search"}, headers=h).status_code == 403
    assert client.get("/api/documents", headers=h).status_code == 200


def test_pdf_upload(client):
    from io import BytesIO

    from reportlab.pdfgen import canvas

    buf = BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, "Digital lending: all loan disbursals shall be made directly into the bank account of the borrower.")
    pdf.showPage()
    pdf.save()
    r = client.post(
        "/api/documents",
        files={"file": ("digital-lending.pdf", buf.getvalue(), "application/pdf")},
        data={"title": "Digital Lending (test)"},
        headers=token(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["chunks"] == 1


def test_eval_pipeline_end_to_end(client):
    h = token(client)
    assert client.post("/api/evals/testset", headers=h).status_code == 200
    for _ in range(50):
        status = client.get("/api/evals/testset/status", headers=h).json()
        if status["status"] != "running":
            break
        time.sleep(0.2)
    assert status["status"] == "done", status
    questions = client.get("/api/evals/questions", headers=h).json()
    assert sum(not q["answerable"] for q in questions) == 10
    assert sum(q["answerable"] for q in questions) >= 3

    run_id = client.post("/api/evals/runs", json={"preset": "4-rerank-refusal"}, headers=h).json()["run_id"]
    for _ in range(100):
        run = [r for r in client.get("/api/evals/runs", headers=h).json() if r["id"] == run_id][0]
        if run["status"] != "running":
            break
        time.sleep(0.3)
    assert run["status"] == "done", run
    m = run["metrics"]
    assert m["questions"] == len(questions)
    for key in ("retrieval_hit_rate", "hallucination_rate", "avg_cost_per_query_usd", "p95_latency_ms"):
        assert key in m
    assert len(client.get(f"/api/evals/runs/{run_id}/results", headers=h).json()) == len(questions)


def test_mcp_requires_token(client):
    assert client.post("/mcp/", json={}).status_code == 401


def test_mcp_lists_tools(client):
    headers = {"Authorization": "Bearer mcp-test", "Accept": "application/json, text/event-stream"}
    init = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
    }
    assert client.post("/mcp/", json=init, headers=headers).status_code == 200
    r = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers)
    assert r.status_code == 200, r.text
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"search_policies", "ask_policy_copilot", "create_jira_ticket"} <= names


def test_metrics_endpoint(client):
    r = client.get("/metrics")
    assert r.status_code == 200 and "copilot_questions_total" in r.text
