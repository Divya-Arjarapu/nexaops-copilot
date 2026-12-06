"""PDF -> page text -> overlapping chunks -> embeddings -> Postgres."""
from __future__ import annotations

import io
import re

from pypdf import PdfReader

from .db import connect
from .providers import Usage, embed

CHUNK_CHARS = 1000
OVERLAP_CHARS = 150


def clean(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Split on paragraph/sentence boundaries where possible, with overlap between chunks."""
    text = clean(text)
    if len(text) <= size:
        return [text] if text else []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"))
            if cut > size * 0.5:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def pdf_pages(data: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(data))
    return [page.extract_text() or "" for page in reader.pages]


def ingest_pages(title: str, pages: list[str], filename: str | None = None, source_url: str | None = None) -> dict:
    """Store one document. `pages` is a list of page texts (page 1 first)."""
    records = []  # (page_number, chunk_index, text)
    for page_no, page_text in enumerate(pages, start=1):
        for chunk in split_text(page_text):
            if len(chunk) >= 40:  # skip headers/footers-only fragments
                records.append((page_no, len(records), chunk))
    if not records:
        raise ValueError("No text found. If this is a scanned PDF, it needs OCR first.")

    usage = Usage()
    vectors: list[list[float]] = []
    for i in range(0, len(records), 64):
        batch_vecs, u = embed([r[2] for r in records[i : i + 64]])
        vectors += batch_vecs
        usage.add(u)

    import numpy as np

    with connect() as conn:
        doc = conn.execute(
            "INSERT INTO documents (title, filename, source_url, pages, chunks) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (title, filename, source_url, len(pages), len(records)),
        ).fetchone()
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, page, chunk_index, content, embedding) VALUES (%s,%s,%s,%s,%s)",
                [(doc["id"], p, idx, txt, np.array(vec)) for (p, idx, txt), vec in zip(records, vectors)],
            )
    return {"document_id": doc["id"], "pages": len(pages), "chunks": len(records), "cost_usd": usage.cost_usd}


def ingest_pdf(data: bytes, filename: str, title: str | None = None, source_url: str | None = None) -> dict:
    pages = pdf_pages(data)
    return ingest_pages(title or filename.rsplit(".", 1)[0], pages, filename=filename, source_url=source_url)
