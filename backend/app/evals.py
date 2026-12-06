"""Evaluation: build a 50-question test set, run it against a retrieval config, score it, and keep every run
so you can show 'before vs after' for each improvement. Results are also pushed to LangSmith when configured."""
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from psycopg.types.json import Jsonb

from .agent import ask, format_sources
from .db import connect
from .providers import Usage, chat
from .retrieval import Hit

UNANSWERABLE_FILE = Path(__file__).with_name("unanswerable.json")

# The four steps of the "before / after" story. Each one adds one improvement.
PRESETS = {
    "1-baseline-vector": {"retrieval_mode": "vector", "reranker": "none", "refusal": False},
    "2-hybrid-search": {"retrieval_mode": "hybrid", "reranker": "none", "refusal": False},
    "3-hybrid-rerank": {"retrieval_mode": "hybrid", "reranker": "flashrank", "refusal": False},
    "4-rerank-refusal": {"retrieval_mode": "hybrid", "reranker": "flashrank", "refusal": True},
}

QGEN_SYSTEM = """You write evaluation questions for a loan-policy assistant used by bank loan officers.
Given ONE passage from a policy document, write ONE realistic question a loan officer might ask that is answered fully by this passage, and the correct answer taken from the passage.
Rules: the question must make sense on its own (do not say "this passage" or "the document"); prefer specific facts such as limits, timelines, conditions, definitions, or required steps; keep the answer under 60 words.
Reply as JSON only: {"question": "...", "answer": "..."}
If the passage has no useful policy content (for example only a table of contents or addresses), reply {"question": "", "answer": ""}."""

JUDGE_SYSTEM = """You grade an AI answer for a loan-policy assistant. Reply as JSON only:
{"faithfulness": <number 0 to 1>, "correct": <true or false>}
faithfulness = share of the answer's factual claims that are directly supported by the SOURCES (1.0 = every claim supported, 0 = none).
correct = true if the answer gives the same key facts as the REFERENCE ANSWER (wording may differ; extra correct detail is fine)."""


def _json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON in: {text[:200]}")
    return json.loads(match.group(0))


# ------------------------------------------------------------------ test set
def generate_testset(n_answerable: int = 40) -> dict:
    """Make questions from random chunks (spread across documents) + add the fixed unanswerable questions."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT id, document_id, page, content FROM (
                   SELECT c.*, row_number() OVER (PARTITION BY document_id ORDER BY random()) AS rn
                   FROM chunks c WHERE length(content) > 250
               ) t ORDER BY rn, random() LIMIT %s""",
            (n_answerable * 2,),
        ).fetchall()
    if not rows:
        raise ValueError("Upload some policy PDFs first.")

    usage, made = Usage(), []
    for row in rows:
        if len(made) >= n_answerable:
            break
        try:
            text, u = chat(QGEN_SYSTEM, f"Passage:\n{row['content']}")
            usage.add(u)
            qa = _json(text)
        except Exception:
            continue
        if qa.get("question") and qa.get("answer"):
            made.append((qa["question"].strip(), qa["answer"].strip(), row["document_id"], row["page"]))

    unanswerable = json.loads(UNANSWERABLE_FILE.read_text())
    with connect() as conn:
        conn.execute("DELETE FROM eval_questions WHERE origin IN ('generated', 'unanswerable')")
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO eval_questions (question, reference_answer, answerable, expected_document_id, expected_page, origin)
                   VALUES (%s,%s,TRUE,%s,%s,'generated')""",
                made,
            )
            cur.executemany(
                """INSERT INTO eval_questions (question, reference_answer, answerable, origin)
                   VALUES (%s,%s,FALSE,'unanswerable')""",
                [(q, "Should refuse: not covered by the documents.") for q in unanswerable],
            )
    return {"answerable": len(made), "unanswerable": len(unanswerable), "cost_usd": round(usage.cost_usd, 4)}


def list_questions() -> list[dict]:
    with connect() as conn:
        return conn.execute(
            """SELECT q.id, q.question, q.reference_answer, q.answerable, q.expected_page, q.origin,
                      d.title AS expected_document
               FROM eval_questions q LEFT JOIN documents d ON d.id = q.expected_document_id ORDER BY q.id"""
        ).fetchall()


# ------------------------------------------------------------------ scoring
def judge(question: str, reference: str, answer: str, sources: list[dict]) -> tuple[float, bool, Usage]:
    hits = [Hit(s["chunk_id"], s["document_id"], s["title"], s["page"], s["content"]) for s in sources]
    user = (
        f"SOURCES:\n{format_sources(hits)}\n\nQUESTION: {question}\n\nREFERENCE ANSWER: {reference}\n\nAI ANSWER: {answer}"
    )
    text, usage = chat(JUDGE_SYSTEM, user)
    data = _json(text)
    return max(0.0, min(1.0, float(data.get("faithfulness", 0)))), bool(data.get("correct")), usage


def score_one(q: dict, config: dict) -> dict:
    result = ask(q["question"], config=config, username="eval", allow_tools=False)
    hit = None
    if q["answerable"] and q["expected_document_id"]:
        hit = any(
            s["document_id"] == q["expected_document_id"] and s["page"] == q["expected_page"]
            for s in result["sources"]
        )
    faith, correct, judge_usage = None, False, Usage()
    if not result["refused"]:
        try:
            faith, correct, judge_usage = judge(q["question"], q["reference_answer"] or "", result["answer"], result["sources"])
        except Exception:
            faith, correct = 0.0, False
    if not q["answerable"]:
        correct = result["refused"]
    hallucinated = (not result["refused"]) and ((not q["answerable"]) or (faith is not None and faith < 0.5))
    return {
        "question_id": q["id"],
        "question": q["question"],
        "answerable": q["answerable"],
        "answer": result["answer"],
        "refused": result["refused"],
        "hit": hit,
        "faithfulness": faith,
        "correct": correct,
        "hallucinated": hallucinated,
        "cost_usd": result["cost_usd"],
        "latency_ms": result["latency_ms"],
        "sources": [{k: s[k] for k in ("title", "page", "score", "cited")} for s in result["sources"]],
        "judge_cost_usd": judge_usage.cost_usd,
    }


def _mean(values) -> float | None:
    values = [float(v) for v in values if v is not None]
    return round(statistics.mean(values), 4) if values else None


def summarize(rows: list[dict]) -> dict:
    ans = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]
    lat = sorted(r["latency_ms"] for r in rows)
    return {
        "questions": len(rows),
        "retrieval_hit_rate": _mean(r["hit"] for r in ans),
        "faithfulness": _mean(r["faithfulness"] for r in ans if not r["refused"]),
        "answer_accuracy": _mean(r["correct"] for r in ans),
        "hallucination_rate": _mean(r["hallucinated"] for r in rows),
        "correct_refusal_rate": _mean(r["refused"] for r in unans),
        "false_refusal_rate": _mean(r["refused"] for r in ans),
        "avg_cost_per_query_usd": round(statistics.mean(r["cost_usd"] for r in rows), 6) if rows else None,
        "avg_latency_ms": int(statistics.mean(lat)) if lat else None,
        "p95_latency_ms": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else None,
        "judge_cost_usd": round(sum(r["judge_cost_usd"] for r in rows), 4),
    }


# ------------------------------------------------------------------ runs
def start_run(name: str, config: dict) -> int:
    with connect() as conn:
        questions = conn.execute("SELECT * FROM eval_questions ORDER BY id").fetchall()
        if not questions:
            raise ValueError("Create the test set first.")
        if conn.execute("SELECT 1 FROM eval_runs WHERE status='running'").fetchone():
            raise ValueError("Another evaluation is still running. Wait for it to finish.")
        run_id = conn.execute(
            "INSERT INTO eval_runs (name, config, status, total) VALUES (%s,%s,'running',%s) RETURNING id",
            (name, Jsonb(config), len(questions)),
        ).fetchone()["id"]
    threading.Thread(target=_run, args=(run_id, name, config, questions), daemon=True).start()
    return run_id


def _run(run_id: int, name: str, config: dict, questions: list[dict]) -> None:
    rows: list[dict] = []
    lock = threading.Lock()

    def work(q):
        try:
            r = score_one(q, config)
        except Exception as e:  # one failed question should not kill the run
            r = {
                "question_id": q["id"], "question": q["question"], "answerable": q["answerable"],
                "answer": f"ERROR: {e}", "refused": False, "hit": False if q["answerable"] else None,
                "faithfulness": 0.0, "correct": False, "hallucinated": False, "cost_usd": 0.0,
                "latency_ms": 0, "sources": [], "judge_cost_usd": 0.0,
            }
        with lock:
            rows.append(r)
            with connect() as conn:
                conn.execute("UPDATE eval_runs SET progress=%s WHERE id=%s", (len(rows), run_id))
        return r

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, questions))
        metrics = summarize(rows)
        with connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO eval_results (run_id, question_id, question, answerable, answer, refused, hit,
                       faithfulness, correct, hallucinated, cost_usd, latency_ms, sources)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    [
                        (run_id, r["question_id"], r["question"], r["answerable"], r["answer"], r["refused"],
                         r["hit"], r["faithfulness"], r["correct"], r["hallucinated"], r["cost_usd"],
                         r["latency_ms"], Jsonb(r["sources"]))
                        for r in rows
                    ],
                )
        note = push_to_langsmith(name, config, questions, rows)
        with connect() as conn:
            conn.execute(
                "UPDATE eval_runs SET status='done', metrics=%s, note=%s, finished_at=now() WHERE id=%s",
                (Jsonb(metrics), note, run_id),
            )
    except Exception as e:
        traceback.print_exc()
        with connect() as conn:
            conn.execute(
                "UPDATE eval_runs SET status='failed', note=%s, finished_at=now() WHERE id=%s", (str(e)[:500], run_id)
            )


def push_to_langsmith(name: str, config: dict, questions: list[dict], rows: list[dict]) -> str | None:
    """Log the finished run as a LangSmith experiment so runs can be compared side by side there too."""
    if not os.getenv("LANGSMITH_API_KEY"):
        return None
    try:
        from langsmith import Client

        client = Client()
        ids = ",".join(str(q["id"]) for q in questions)
        dataset_name = f"nexaops-loan-policy-evals-{hashlib.md5(ids.encode()).hexdigest()[:6]}"
        if not client.has_dataset(dataset_name=dataset_name):
            ds = client.create_dataset(dataset_name, description="NexaOps loan policy copilot test set")
            client.create_examples(
                dataset_id=ds.id,
                inputs=[{"question_id": q["id"], "question": q["question"]} for q in questions],
                outputs=[{"reference": q["reference_answer"], "answerable": q["answerable"]} for q in questions],
            )
        by_id = {r["question_id"]: r for r in rows}

        def target(inputs: dict) -> dict:
            r = by_id[inputs["question_id"]]
            return {"answer": r["answer"], "refused": r["refused"], "metrics": r}

        def nexaops_metrics(outputs: dict) -> dict:
            r = outputs["metrics"]
            results = [
                {"key": "hallucinated", "score": int(r["hallucinated"])},
                {"key": "correct", "score": int(r["correct"])},
                {"key": "cost_usd", "score": r["cost_usd"]},
                {"key": "latency_ms", "score": r["latency_ms"]},
            ]
            if r["hit"] is not None:
                results.append({"key": "retrieval_hit", "score": int(r["hit"])})
            if r["faithfulness"] is not None:
                results.append({"key": "faithfulness", "score": r["faithfulness"]})
            return {"results": results}

        client.evaluate(
            target,
            data=dataset_name,
            evaluators=[nexaops_metrics],
            experiment_prefix=name,
            metadata=config,
            max_concurrency=4,
        )
        return "Also logged to LangSmith"
    except Exception as e:  # noqa: BLE001
        return f"LangSmith upload skipped: {str(e)[:200]}"


def list_runs() -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "SELECT id, name, config, status, progress, total, metrics, note, created_at, finished_at FROM eval_runs ORDER BY id"
        ).fetchall()


def run_results(run_id: int) -> list[dict]:
    with connect() as conn:
        return conn.execute("SELECT * FROM eval_results WHERE run_id=%s ORDER BY question_id", (run_id,)).fetchall()
