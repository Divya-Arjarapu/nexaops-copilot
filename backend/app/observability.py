"""Monitoring: Prometheus metrics (scraped by Grafana Cloud) and JSON logs shipped to Grafana Loki
(or to a local Elasticsearch when ELASTICSEARCH_URL is set)."""
from __future__ import annotations

import json
import logging
import queue
import sys
import threading
import time

import httpx
from prometheus_client import Counter, Histogram

from .config import get_settings

QUESTIONS = Counter("copilot_questions_total", "Questions answered", ["outcome"])
TOKENS = Counter("copilot_tokens_total", "LLM tokens used", ["kind"])
COST = Counter("copilot_cost_usd_total", "Estimated LLM cost in USD")
LATENCY = Histogram(
    "copilot_latency_seconds", "End-to-end answer latency", buckets=(0.5, 1, 2, 3, 5, 8, 13, 21, 34)
)
TOP_SCORE = Histogram(
    "copilot_top_source_score", "Score of the best source", buckets=(0.01, 0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 1.0)
)
TICKETS = Counter("copilot_jira_tickets_total", "Jira tickets created")


def record_answer(result: dict) -> None:
    outcome = "ticket" if result.get("ticket") else ("refused" if result["refused"] else "answered")
    QUESTIONS.labels(outcome).inc()
    TOKENS.labels("input").inc(result["input_tokens"])
    TOKENS.labels("output").inc(result["output_tokens"])
    COST.inc(result["cost_usd"])
    LATENCY.observe(result["latency_ms"] / 1000)
    if result["sources"]:
        TOP_SCORE.observe(result["sources"][0]["score"])
    if result.get("ticket"):
        TICKETS.inc()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        data.update(getattr(record, "extra_fields", {}))
        if record.exc_info:
            data["error"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


class HttpShipper(logging.Handler):
    """Collects log lines in memory and sends them every 2 seconds from a background thread."""

    def __init__(self, sink: str):
        super().__init__()
        self.sink = sink
        self.q: queue.Queue = queue.Queue(maxsize=5000)
        self.setFormatter(JsonFormatter())
        threading.Thread(target=self._loop, daemon=True).start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.q.put_nowait((time.time_ns(), record.levelname.lower(), self.format(record)))
        except queue.Full:
            pass

    def _loop(self) -> None:
        client = httpx.Client(timeout=10)
        while True:
            time.sleep(2)
            batch = []
            while not self.q.empty() and len(batch) < 500:
                batch.append(self.q.get_nowait())
            if not batch:
                continue
            try:
                self._send(client, batch)
            except Exception as e:  # never crash the app because logging failed
                print(f"log shipping failed: {e}", file=sys.stderr)

    def _send(self, client: httpx.Client, batch: list) -> None:
        s = get_settings()
        if self.sink == "loki":
            streams: dict[str, list] = {}
            for ts, level, line in batch:
                streams.setdefault(level, []).append([str(ts), line])
            body = {
                "streams": [
                    {"stream": {"app": "nexaops-copilot", "level": lvl}, "values": vals}
                    for lvl, vals in streams.items()
                ]
            }
            client.post(s.loki_url, json=body, auth=(s.loki_user, s.loki_token)).raise_for_status()
        else:  # elasticsearch bulk API
            lines = []
            for ts, level, line in batch:
                doc = json.loads(line)
                doc["@timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts / 1e9)) + "Z"
                lines += [json.dumps({"index": {"_index": "nexaops-logs"}}), json.dumps(doc)]
            client.post(
                s.elasticsearch_url.rstrip("/") + "/_bulk",
                content="\n".join(lines) + "\n",
                headers={"Content-Type": "application/x-ndjson"},
            ).raise_for_status()


def setup_logging() -> logging.Logger:
    s = get_settings()
    log = logging.getLogger("nexaops")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(JsonFormatter())
    log.addHandler(console)
    if s.loki_url and s.loki_user and s.loki_token:
        log.addHandler(HttpShipper("loki"))
    if s.elasticsearch_url:
        log.addHandler(HttpShipper("elasticsearch"))
    return log


def log_event(log: logging.Logger, msg: str, **fields) -> None:
    log.info(msg, extra={"extra_fields": fields})
