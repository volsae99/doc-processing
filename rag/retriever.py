from dataclasses import dataclass

import psycopg2
import psycopg2.extras
from pgvector.psycopg2 import register_vector

from config import POSTGRES_DSN, TOP_K
from rag.embedder import embed, serialize_record


@dataclass
class RetrievalResult:
    examples:         list[dict]
    level:            int    # 1 = most specific, 5 = cold start
    level_name:       str
    filters_applied:  dict
    confidence_label: str    # "high" | "good" | "medium" | "low" | "cold_start"


# Ordered from most specific to least specific.
# The retriever tries each level in sequence and stops at the first
# that returns >= min_results records.
FALLBACK_LEVELS = [
    {"level": 1, "name": "full match",
     "confidence": "high",
     "filters": ["client_id", "source_format", "asset_class"]},
    {"level": 2, "name": "client + format",
     "confidence": "good",
     "filters": ["client_id", "source_format"]},
    {"level": 3, "name": "client only",
     "confidence": "medium",
     "filters": ["client_id"]},
    {"level": 4, "name": "format + asset class (cross-client)",
     "confidence": "low",
     "filters": ["source_format", "asset_class"]},
    {"level": 5, "name": "pure vector — no metadata",
     "confidence": "cold_start",
     "filters": []},
]


class RAGRetriever:
    def __init__(self):
        self.conn = psycopg2.connect(POSTGRES_DSN)
        register_vector(self.conn)
        psycopg2.extras.register_uuid()

    def retrieve(
        self,
        source_record:  dict,
        metadata:       dict | None = None,
        top_k:          int   = TOP_K,
        min_confidence: float = 0.6,
        approved_only:  bool  = True,
        min_results:    int   = 1,
    ) -> RetrievalResult:
        """
        Two-phase retrieval with graceful metadata degradation.

        Phase 1 — SQL WHERE narrows the candidate pool by metadata.
        Phase 2 — pgvector cosine distance ranks within that pool.

        Falls back through FALLBACK_LEVELS until min_results is reached.
        """
        metadata     = metadata or {}
        query_vector = embed(serialize_record(source_record))
        last_results: list[dict] = []

        for spec in FALLBACK_LEVELS:
            active_filters = {
                col: metadata[col]
                for col in spec["filters"]
                if metadata.get(col)
            }

            results = self._query(
                query_vector=query_vector,
                filters=active_filters,
                approved_only=approved_only,
                min_confidence=min_confidence,
                top_k=top_k,
            )
            last_results = results

            if len(results) >= min_results:
                return RetrievalResult(
                    examples=results,
                    level=spec["level"],
                    level_name=spec["name"],
                    filters_applied=active_filters,
                    confidence_label=spec["confidence"],
                )

        # Exhausted all levels
        return RetrievalResult(
            examples=last_results,
            level=5,
            level_name="pure vector — no metadata",
            filters_applied={},
            confidence_label="cold_start",
        )

    def _query(
        self,
        query_vector:   list[float],
        filters:        dict,
        approved_only:  bool,
        min_confidence: float,
        top_k:          int,
    ) -> list[dict]:
        conditions = ["confidence_score >= %s", "is_active = TRUE"]
        params: list = [min_confidence]

        if approved_only:
            conditions.append("was_human_approved = TRUE")

        for col, val in filters.items():
            conditions.append(f"{col} = %s")
            params.append(val)

        where = "WHERE " + " AND ".join(conditions)

        sql = f"""
            SELECT
                source_text, field_mapping, transformed_record,
                confidence_score, was_human_approved,
                client_id, source_format, asset_class,
                1 - (embedding <=> %s::vector) AS similarity
            FROM transformation_examples
            {where}
            ORDER BY embedding <=> %s::vector
            LIMIT %s
        """
        params = [query_vector] + params + [query_vector, top_k]

        with self.conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def close(self):
        self.conn.close()
