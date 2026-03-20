import hashlib
import json
import uuid
from dataclasses import dataclass

import psycopg2
import psycopg2.extras
from pgvector.psycopg2 import register_vector

from config import POSTGRES_DSN
from rag.embedder import embed, serialize_record


@dataclass
class StoreResult:
    action:      str         # "inserted" | "replaced" | "skipped"
    new_id:      str | None
    replaced_id: str | None
    reason:      str


class RAGStore:
    def __init__(self):
        self.conn = psycopg2.connect(POSTGRES_DSN)
        register_vector(self.conn)
        psycopg2.extras.register_uuid()

    # ── Public API ────────────────────────────────────────────────────────

    def store_example(
        self,
        source_record:      dict,
        field_mapping:      dict,
        transformed_record: dict,
        metadata:           dict,
        confidence:         float = 1.0,
        human_approved:     bool  = False,
    ) -> StoreResult:
        """
        Embed and store a successful transformation.
        Handles insert / replace / skip logic automatically.
        """
        source_text  = serialize_record(source_record, field_mapping)
        hash_input   = source_text + json.dumps(metadata, sort_keys=True)
        content_hash = hashlib.sha256(hash_input.encode()).hexdigest()

        existing = self._find_active(content_hash)

        if existing is None:
            return self._insert(
                source_text, content_hash, field_mapping,
                transformed_record, metadata, confidence,
                human_approved, version=1,
            )

        existing_score    = float(existing["confidence_score"])
        existing_approved = existing["was_human_approved"]

        should_replace = (
            (human_approved and not existing_approved) or
            (human_approved == existing_approved and confidence > existing_score)
        )

        if should_replace:
            return self._replace(
                old_id=str(existing["id"]),
                old_version=existing["version"],
                source_text=source_text,
                content_hash=content_hash,
                field_mapping=field_mapping,
                transformed_record=transformed_record,
                metadata=metadata,
                confidence=confidence,
                human_approved=human_approved,
            )

        return StoreResult(
            action="skipped",
            new_id=None,
            replaced_id=None,
            reason=(
                f"Existing record (score={existing_score:.2f}, "
                f"human={existing_approved}) is higher quality than "
                f"incoming (score={confidence:.2f}, human={human_approved})"
            ),
        )

    def get_record_history(self, content_hash: str) -> list[dict]:
        """Return full version chain for audit purposes."""
        with self.conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(
                """
                SELECT id, version, confidence_score, was_human_approved,
                       is_active, superseded_by, created_at, updated_at
                FROM transformation_examples
                WHERE content_hash = %s
                ORDER BY version ASC
                """,
                (content_hash,),
            )
            return [dict(r) for r in cur.fetchall()]

    def close(self):
        self.conn.close()

    # ── Internal helpers ──────────────────────────────────────────────────

    def _find_active(self, content_hash: str) -> dict | None:
        with self.conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(
                """
                SELECT id, confidence_score, was_human_approved, version
                FROM transformation_examples
                WHERE content_hash = %s AND is_active = TRUE
                """,
                (content_hash,),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def _insert(
        self, source_text, content_hash, field_mapping,
        transformed_record, metadata, confidence,
        human_approved, version,
    ) -> StoreResult:
        new_id    = str(uuid.uuid4())
        embedding = embed(source_text)

        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO transformation_examples
                    (id, source_text, embedding, content_hash,
                     client_id, source_format, asset_class,
                     domicile, currency,
                     field_mapping, transformed_record,
                     confidence_score, was_human_approved,
                     is_active, version, source_file)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s)
                """,
                (
                    new_id, source_text, embedding, content_hash,
                    metadata.get("client_id"),
                    metadata.get("source_format"),
                    metadata.get("asset_class"),
                    metadata.get("domicile"),
                    metadata.get("currency"),
                    json.dumps(field_mapping),
                    json.dumps(transformed_record, default=str),
                    confidence, human_approved,
                    version,
                    metadata.get("source_file"),
                ),
            )
        self.conn.commit()
        return StoreResult(
            action="inserted", new_id=new_id, replaced_id=None,
            reason=f"New record (v{version}, score={confidence:.2f})",
        )

    def _replace(
        self, old_id, old_version,
        source_text, content_hash, field_mapping,
        transformed_record, metadata, confidence, human_approved,
    ) -> StoreResult:
        new_id    = str(uuid.uuid4())
        embedding = embed(source_text)

        with self.conn.cursor() as cur:
            cur.execute(
                """
                UPDATE transformation_examples
                SET is_active = FALSE, superseded_by = %s, updated_at = NOW()
                WHERE id = %s
                """,
                (new_id, old_id),
            )
            cur.execute(
                """
                INSERT INTO transformation_examples
                    (id, source_text, embedding, content_hash,
                     client_id, source_format, asset_class,
                     domicile, currency,
                     field_mapping, transformed_record,
                     confidence_score, was_human_approved,
                     is_active, version, source_file)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s)
                """,
                (
                    new_id, source_text, embedding, content_hash,
                    metadata.get("client_id"),
                    metadata.get("source_format"),
                    metadata.get("asset_class"),
                    metadata.get("domicile"),
                    metadata.get("currency"),
                    json.dumps(field_mapping),
                    json.dumps(transformed_record, default=str),
                    confidence, human_approved,
                    old_version + 1,
                    metadata.get("source_file"),
                ),
            )
        self.conn.commit()
        return StoreResult(
            action="replaced", new_id=new_id, replaced_id=old_id,
            reason=(
                f"Replaced v{old_version} with v{old_version + 1} "
                f"(score={confidence:.2f}, human={human_approved})"
            ),
        )
