import json
import psycopg2
import psycopg2.extras
from config import POSTGRES_DSN
from agent.confidence import ConfidenceReport

QUARANTINE_DDL = """
CREATE TABLE IF NOT EXISTS quarantine_queue (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_file      TEXT,
    source_record    JSONB,
    transformed      JSONB,
    confidence_score FLOAT,
    checks           JSONB,
    flags            TEXT[],
    retrieval_level  INT,
    created_at       TIMESTAMPTZ DEFAULT NOW(),
    reviewed         BOOLEAN DEFAULT FALSE,
    reviewed_at      TIMESTAMPTZ,
    resolution       TEXT
);
"""


class QuarantineQueue:
    def __init__(self):
        self.conn = psycopg2.connect(POSTGRES_DSN)
        psycopg2.extras.register_uuid()
        self._ensure_table()

    def _ensure_table(self):
        with self.conn.cursor() as cur:
            cur.execute(QUARANTINE_DDL)
        self.conn.commit()

    def enqueue(
        self,
        source_record: dict,
        transformed:   dict,
        report:        ConfidenceReport,
        source_file:   str = "",
    ) -> str:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO quarantine_queue
                    (source_file, source_record, transformed,
                     confidence_score, checks, flags, retrieval_level)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    source_file,
                    json.dumps(source_record, default=str),
                    json.dumps(transformed, default=str),
                    report.score,
                    json.dumps(report.checks),
                    report.flags,
                    report.retrieval_level,
                ),
            )
            row_id = str(cur.fetchone()[0])
        self.conn.commit()
        return row_id

    def pending_count(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM quarantine_queue WHERE reviewed = FALSE"
            )
            return cur.fetchone()[0]

    def close(self):
        self.conn.close()
