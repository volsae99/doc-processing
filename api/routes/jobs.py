from fastapi import APIRouter, Depends, HTTPException

from api.dependencies import get_db
from api.schemas import JobResultResponse, JobStatus, RecordResult

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobResultResponse)
def get_job(job_id: str, db=Depends(get_db)):
    """Retrieve the current status and results for a transformation job."""
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT id, status, source_file, metadata, result,
                   error, created_at, completed_at
            FROM transform_jobs
            WHERE id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()

    if not row:
        raise HTTPException(404, f"Job '{job_id}' not found.")

    (id_, status, source_file, _meta, result,
     error, created_at, completed_at) = row

    records: list[RecordResult] = []
    total = approved = quarantined = 0
    pass_rate = 0.0

    if result:
        total       = result.get("total", 0)
        approved    = result.get("approved", 0)
        quarantined = result.get("quarantined", 0)
        pass_rate   = result.get("pass_rate", 0.0)
        records     = [RecordResult(**r) for r in result.get("records", [])]

    return JobResultResponse(
        job_id=id_,
        status=JobStatus(status),
        source_file=source_file or "",
        created_at=created_at,
        completed_at=completed_at,
        total=total,
        approved=approved,
        quarantined=quarantined,
        pass_rate=pass_rate,
        records=records,
        error=error,
    )


@router.get("", tags=["jobs"])
def list_jobs(
    limit:  int       = 20,
    status: str | None = None,
    db=Depends(get_db),
):
    """List recent jobs, optionally filtered by status."""
    sql    = """
        SELECT id, status, source_file, created_at, completed_at
        FROM transform_jobs
    """
    params: list = []

    if status:
        sql += " WHERE status = %s"
        params.append(status)

    sql += " ORDER BY created_at DESC LIMIT %s"
    params.append(limit)

    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    return [
        {
            "job_id":       r[0],
            "status":       r[1],
            "source_file":  r[2],
            "created_at":   r[3],
            "completed_at": r[4],
        }
        for r in rows
    ]
