import json
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg2
from pgvector.psycopg2 import register_vector

from agent.ingestion import FileIngester
from agent.quarantine import QuarantineQueue
from agent.schema_detector import SchemaDetector
from agent.threshold_policy import get_threshold
from agent.transformer_rag import RAGTransformer
from agent.validator_auto import AutoValidator
from config import POSTGRES_DSN
from rag.store import RAGStore

UPLOAD_DIR = Path("/tmp/smart_routing_uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _db():
    conn = psycopg2.connect(POSTGRES_DSN)
    register_vector(conn)
    return conn


def _set_status(conn, job_id: str, status: str, **kwargs):
    sets   = {"status": status}
    sets.update(kwargs)
    cols   = ", ".join(f"{k} = %s" for k in sets)
    vals   = [
        json.dumps(v, default=str) if isinstance(v, (dict, list)) else v
        for v in sets.values()
    ]
    vals.append(job_id)
    with conn.cursor() as cur:
        cur.execute(f"UPDATE transform_jobs SET {cols} WHERE id = %s", vals)
    conn.commit()


async def run_transform_job(
    job_id:      str,
    file_path:   Path,
    metadata:    dict,
    threshold:   float,
    webhook_url: str | None,
):
    """
    Full async-friendly pipeline. Runs in FastAPI's thread pool via
    asyncio.to_thread() so blocking I/O stays off the event loop.
    """
    conn      = _db()
    error_msg = None
    records_out: list[dict] = []

    _set_status(conn, job_id, "processing")

    try:
        ingester   = FileIngester()
        detector   = SchemaDetector()
        validator  = AutoValidator(threshold=threshold)
        rag_store  = RAGStore()
        quarantine = QuarantineQueue()

        # ── 1. Ingest ────────────────────────────────────────────────────
        records, meta = ingester.ingest(str(file_path))
        meta.update(metadata)
        meta["filepath"] = str(file_path)

        # ── 2. Schema detection + optional client inference ───────────────
        mapping  = detector.detect(records, meta)
        inferred = detector.infer_client(records)
        if inferred.get("client_id") and not meta.get("client_id"):
            meta["client_id"] = inferred["client_id"]

        transformer = RAGTransformer(mapping, meta)

        # ── 3. Transform each row ────────────────────────────────────────
        for i, record in enumerate(records):
            transformed, llm_flags, retrieval = transformer.transform_record(record)

            dyn_threshold    = get_threshold(meta, transformed)
            validator.threshold = dyn_threshold

            report = validator.validate(
                transformed=transformed,
                source_record=record,
                retrieval_level=retrieval.level,
            )
            report.flags.extend(llm_flags)

            if report.passed:
                row_status = "approved"
                # Only seed RAG store with high-confidence auto-approvals
                if report.score >= 0.90:
                    rag_store.store_example(
                        source_record=record,
                        field_mapping=mapping.get("mapping", {}),
                        transformed_record=transformed,
                        metadata={
                            "client_id":    meta.get("client_id"),
                            "source_format": meta.get("format"),
                            "asset_class":  transformed.get("asset_class"),
                            "domicile":     transformed.get("domicile"),
                            "currency":     transformed.get("currency"),
                            "source_file":  meta.get("filepath"),
                        },
                        confidence=report.score,
                        human_approved=False,
                    )
            else:
                row_status = "quarantined"
                quarantine.enqueue(
                    record, transformed, report,
                    source_file=meta.get("filepath", ""),
                )

            records_out.append({
                "row":             i,
                "status":          row_status,
                "data":            transformed,
                "confidence":      report.score,
                "flags":           report.flags,
                "retrieval_level": retrieval.level,
            })

        transformer.close()

        approved    = sum(1 for r in records_out if r["status"] == "approved")
        quarantined = len(records_out) - approved

        result = {
            "total":       len(records),
            "approved":    approved,
            "quarantined": quarantined,
            "pass_rate":   approved / len(records) if records else 0.0,
            "records":     records_out,
        }

        _set_status(
            conn, job_id, "completed",
            result=result,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

    except Exception as exc:
        error_msg = traceback.format_exc()
        _set_status(
            conn, job_id, "failed",
            error=str(exc),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
    finally:
        conn.close()
        file_path.unlink(missing_ok=True)

    # ── 4. Webhook callback ───────────────────────────────────────────────
    if webhook_url:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    webhook_url,
                    json={
                        "job_id": job_id,
                        "status": "failed" if error_msg else "completed",
                        "error":  error_msg,
                    },
                )
        except Exception:
            pass  # webhook failure is non-fatal
