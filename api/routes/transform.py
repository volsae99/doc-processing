import asyncio
import json
import uuid
from pathlib import Path

import psycopg2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from api.background import UPLOAD_DIR, run_transform_job
from api.dependencies import get_db
from api.schemas import JobCreatedResponse, JobStatus

router = APIRouter(prefix="/transform", tags=["transform"])

ALLOWED_SUFFIXES = {".csv", ".xlsx", ".xls", ".pdf"}


@router.post("", response_model=JobCreatedResponse, status_code=202)
async def submit_transform(
    request:              Request,
    file:                 UploadFile = File(..., description="CSV, Excel, or PDF"),
    client_id:            str | None = Form(None),
    asset_class:          str | None = Form(None),
    confidence_threshold: float      = Form(0.82),
    webhook_url:          str | None = Form(None),
    db=Depends(get_db),
):
    """
    Upload a source file and kick off an async transformation job.

    Returns HTTP 202 immediately with a job_id. Poll GET /jobs/{job_id}
    for status and results. Optionally supply a webhook_url that will
    receive a POST when the job completes.
    """
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            422,
            f"Unsupported file type '{suffix}'. "
            f"Allowed: {sorted(ALLOWED_SUFFIXES)}",
        )

    job_id    = str(uuid.uuid4())
    save_path = UPLOAD_DIR / f"{job_id}{suffix}"

    content = await file.read()
    save_path.write_bytes(content)

    metadata = {
        "client_id":   client_id,
        "asset_class": asset_class,
        "format":      suffix.lstrip("."),
    }

    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO transform_jobs (id, status, source_file, metadata)
            VALUES (%s, 'pending', %s, %s)
            """,
            (job_id, file.filename, json.dumps(metadata)),
        )
    db.commit()

    asyncio.create_task(
        run_transform_job(
            job_id=job_id,
            file_path=save_path,
            metadata=metadata,
            threshold=confidence_threshold,
            webhook_url=webhook_url,
        )
    )

    base_url = str(request.base_url).rstrip("/")
    return JobCreatedResponse(
        job_id=job_id,
        status=JobStatus.pending,
        message="Job accepted. Poll poll_url for results.",
        poll_url=f"{base_url}/jobs/{job_id}",
    )
