"""Postgres access. One table for documents, one for chunks (with a vector column and a full-text column)."""
from contextlib import contextmanager

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from .config import get_settings


@contextmanager
def connect():
    conn = psycopg.connect(get_settings().database_url, row_factory=dict_row, autocommit=True)
    try:
        register_vector(conn)
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    dim = get_settings().embed_dim
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                filename TEXT,
                source_url TEXT,
                pages INT DEFAULT 0,
                chunks INT DEFAULT 0,
                created_at TIMESTAMPTZ DEFAULT now()
            )"""
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS chunks (
                id SERIAL PRIMARY KEY,
                document_id INT REFERENCES documents(id) ON DELETE CASCADE,
                page INT,
                chunk_index INT,
                content TEXT NOT NULL,
                embedding vector({dim}),
                tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
            )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING gin(tsv)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_logs (
                id SERIAL PRIMARY KEY,
                username TEXT,
                question TEXT,
                answer TEXT,
                refused BOOLEAN,
                sources JSONB,
                input_tokens INT,
                output_tokens INT,
                cost_usd DOUBLE PRECISION,
                latency_ms INT,
                created_at TIMESTAMPTZ DEFAULT now()
            )"""
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_questions (
                id SERIAL PRIMARY KEY,
                question TEXT NOT NULL,
                reference_answer TEXT,
                answerable BOOLEAN DEFAULT TRUE,
                expected_document_id INT,
                expected_page INT,
                origin TEXT DEFAULT 'generated',
                created_at TIMESTAMPTZ DEFAULT now()
            )"""
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_runs (
                id SERIAL PRIMARY KEY,
                name TEXT,
                config JSONB,
                status TEXT,
                progress INT DEFAULT 0,
                total INT DEFAULT 0,
                metrics JSONB,
                note TEXT,
                created_at TIMESTAMPTZ DEFAULT now(),
                finished_at TIMESTAMPTZ
            )"""
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_results (
                id SERIAL PRIMARY KEY,
                run_id INT REFERENCES eval_runs(id) ON DELETE CASCADE,
                question_id INT,
                question TEXT,
                answerable BOOLEAN,
                answer TEXT,
                refused BOOLEAN,
                hit BOOLEAN,
                faithfulness DOUBLE PRECISION,
                correct BOOLEAN,
                hallucinated BOOLEAN,
                cost_usd DOUBLE PRECISION,
                latency_ms INT,
                sources JSONB
            )"""
        )
        # Any run left "running" by a restart is marked failed so the UI does not wait forever.
        conn.execute("UPDATE eval_runs SET status='failed', note='Server restarted during run' WHERE status='running'")
