from functools import lru_cache

import psycopg2
from pgvector.psycopg2 import register_vector

from agent.quarantine import QuarantineQueue
from agent.validator_auto import AutoValidator
from config import POSTGRES_DSN
from rag.store import RAGStore

JOBS_DDL = """
CREATE TABLE IF NOT EXISTS transform_jobs (
    id           TEXT PRIMARY KEY,
    status       TEXT NOT NULL DEFAULT 'pending',
    source_file  TEXT,
    metadata     JSONB,
    result       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);
"""


@lru_cache(maxsize=1)
def get_validator() -> AutoValidator:
    return AutoValidator()


@lru_cache(maxsize=1)
def get_quarantine() -> QuarantineQueue:
    return QuarantineQueue()


@lru_cache(maxsize=1)
def get_rag_store() -> RAGStore:
    return RAGStore()


def get_db():
    """FastAPI dependency — yields a connection, closes on teardown."""
    conn = psycopg2.connect(POSTGRES_DSN)
    register_vector(conn)
    try:
        yield conn
    finally:
        conn.close()
