"""NexaOps Loan Policy Copilot API."""
from __future__ import annotations

import base64
import hmac
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import evals, jira
from .agent import ask
from .auth import admin_only, check_demo_limit, current_user, login
from .config import get_settings
from .db import connect, init_db
from .ingest import ingest_pdf
from .mcp_server import build_mcp_app, mcp
from .observability import log_event, record_answer, setup_logging
from .retrieval import warm_up

log = setup_logging()
mcp_app = build_mcp_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    threading.Thread(target=warm_up, daemon=True).start()
    log_event(log, "startup", provider=get_settings().llm_provider)
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="NexaOps Loan Policy Copilot", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/mcp", mcp_app)


@app.middleware("http")
async def access_log(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    if request.url.path not in ("/metrics", "/api/health"):
        log_event(
            log, "request", method=request.method, path=request.url.path, status=response.status_code,
            ms=int((time.perf_counter() - start) * 1000),
        )
    return response


# ------------------------------------------------------------------ auth
class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def do_login(body: LoginIn):
    return login(body.username, body.password)


@app.get("/api/me")
def me(user: dict = Depends(current_user)):
    return user


@app.get("/api/health")
def health():
    s = get_settings()
    return {"status": "ok", "provider": s.llm_provider, "jira": jira.is_configured(), "mcp": bool(s.mcp_token)}


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


@app.post("/api/chat")
def chat_endpoint(body: ChatIn, user: dict = Depends(current_user)):
    check_demo_limit(user)
    try:
        result = ask(body.question, username=user["username"], allow_tools=user["role"] == "admin")
    except Exception as e:
        log.exception("chat failed")
        raise HTTPException(502, f"The AI service failed: {e}")
    record_answer(result)
    with connect() as conn:
        conn.execute(
            """INSERT INTO chat_logs (username, question, answer, refused, sources, input_tokens, output_tokens, cost_usd, latency_ms)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (user["username"], body.question, result["answer"], result["refused"],
             Jsonb([{k: s[k] for k in ("title", "page", "score", "cited")} for s in result["sources"]]),
             result["input_tokens"], result["output_tokens"], result["cost_usd"], result["latency_ms"]),
        )
    log_event(log, "answer", user=user["username"], refused=result["refused"], cost_usd=result["cost_usd"],
              latency_ms=result["latency_ms"], top_score=result["sources"][0]["score"] if result["sources"] else None)
    return result


class TicketIn(BaseModel):
    question: str
    answer: str = ""


@app.post("/api/tickets")
def create_ticket(body: TicketIn, user: dict = Depends(admin_only)):
    try:
        t = jira.create_issue(
            summary=f"Policy query: {body.question[:180]}",
            description=f"Raised from NexaOps Copilot by {user['username']}.\n\nQuestion: {body.question}\n\nCopilot answer: {body.answer}",
        )
    except jira.JiraNotConfigured as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))
    log_event(log, "jira_ticket", key=t["key"])
    return t


# ------------------------------------------------------------------ documents
@app.get("/api/documents")
def list_documents(user: dict = Depends(current_user)):
    with connect() as conn:
        return conn.execute("SELECT id, title, filename, source_url, pages, chunks, created_at FROM documents ORDER BY id").fetchall()


@app.post("/api/documents")
def upload_document(
    file: UploadFile = File(...),
    title: str = Form(""),
    source_url: str = Form(""),
    user: dict = Depends(admin_only),
):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF file")
    data = file.file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(400, "PDF is larger than 25 MB")
    try:
        info = ingest_pdf(data, file.filename, title.strip() or None, source_url.strip() or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log_event(log, "document_ingested", filename=file.filename, **info)
    return info


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int, user: dict = Depends(admin_only)):
    with connect() as conn:
        conn.execute("DELETE FROM documents WHERE id=%s", (doc_id,))
    return {"deleted": doc_id}


# ------------------------------------------------------------------ evals
_testset_job = {"status": "idle", "result": None, "error": None}


@app.get("/api/evals/questions")
def eval_questions(user: dict = Depends(current_user)):
    return evals.list_questions()


@app.post("/api/evals/testset")
def make_testset(user: dict = Depends(admin_only)):
    if _testset_job["status"] == "running":
        raise HTTPException(409, "Already generating")

    def job():
        _testset_job.update(status="running", result=None, error=None)
        try:
            _testset_job.update(status="done", result=evals.generate_testset())
        except Exception as e:
            _testset_job.update(status="failed", error=str(e))

    threading.Thread(target=job, daemon=True).start()
    return {"status": "running"}


@app.get("/api/evals/testset/status")
def testset_status(user: dict = Depends(current_user)):
    return _testset_job


@app.delete("/api/evals/questions/{qid}")
def delete_question(qid: int, user: dict = Depends(admin_only)):
    with connect() as conn:
        conn.execute("DELETE FROM eval_questions WHERE id=%s", (qid,))
    return {"deleted": qid}


class QuestionIn(BaseModel):
    question: str
    reference_answer: str = ""
    answerable: bool = True


@app.post("/api/evals/questions")
def add_question(body: QuestionIn, user: dict = Depends(admin_only)):
    with connect() as conn:
        row = conn.execute(
            "INSERT INTO eval_questions (question, reference_answer, answerable, origin) VALUES (%s,%s,%s,'manual') RETURNING id",
            (body.question, body.reference_answer, body.answerable),
        ).fetchone()
    return row


@app.get("/api/evals/presets")
def presets(user: dict = Depends(current_user)):
    return evals.PRESETS


class RunIn(BaseModel):
    preset: str


@app.post("/api/evals/runs")
def start_eval(body: RunIn, user: dict = Depends(admin_only)):
    if body.preset not in evals.PRESETS:
        raise HTTPException(400, "Unknown preset")
    try:
        run_id = evals.start_run(body.preset, evals.PRESETS[body.preset])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"run_id": run_id}


@app.get("/api/evals/runs")
def runs(user: dict = Depends(current_user)):
    return evals.list_runs()


@app.get("/api/evals/runs/{run_id}/results")
def results(run_id: int, user: dict = Depends(current_user)):
    return evals.run_results(run_id)


@app.delete("/api/evals/runs/{run_id}")
def delete_run(run_id: int, user: dict = Depends(admin_only)):
    with connect() as conn:
        conn.execute("DELETE FROM eval_runs WHERE id=%s", (run_id,))
    return {"deleted": run_id}


# ------------------------------------------------------------------ stats + metrics
@app.get("/api/stats")
def stats(user: dict = Depends(current_user)):
    with connect() as conn:
        return conn.execute(
            """SELECT (SELECT count(*) FROM documents) AS documents,
                      (SELECT count(*) FROM chunks) AS chunks,
                      (SELECT count(*) FROM chat_logs) AS questions,
                      (SELECT coalesce(avg(refused::int), 0) FROM chat_logs) AS refusal_rate,
                      (SELECT coalesce(avg(cost_usd), 0) FROM chat_logs) AS avg_cost_usd,
                      (SELECT coalesce(avg(latency_ms), 0)::int FROM chat_logs) AS avg_latency_ms"""
        ).fetchone()


@app.get("/metrics")
def metrics(request: Request):
    s = get_settings()
    if s.metrics_password:
        expected = "Basic " + base64.b64encode(f"{s.metrics_user}:{s.metrics_password}".encode()).decode()
        if not hmac.compare_digest(request.headers.get("authorization", ""), expected):
            return PlainTextResponse("unauthorized", status_code=401, headers={"WWW-Authenticate": "Basic"})
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)
