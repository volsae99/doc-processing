from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from api.dependencies import get_db, get_rag_store
from api.schemas import QuarantineItem, QuarantineResolveRequest

router = APIRouter(prefix="/quarantine", tags=["quarantine"])


@router.get("", response_model=list[QuarantineItem])
def list_quarantine(
    reviewed: bool = False,
    limit:    int  = 50,
    db=Depends(get_db),
):
    """Return quarantine items — pending by default, or resolved if reviewed=true."""
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT id, source_file, source_record, transformed,
                   confidence_score, flags, retrieval_level,
                   created_at, reviewed
            FROM quarantine_queue
            WHERE reviewed = %s
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (reviewed, limit),
        )
        rows = cur.fetchall()

    return [
        QuarantineItem(
            id=str(r[0]),
            source_file=r[1] or "",
            source_record=r[2] or {},
            transformed=r[3] or {},
            confidence_score=r[4],
            flags=r[5] or [],
            retrieval_level=r[6],
            created_at=r[7],
            reviewed=r[8],
        )
        for r in rows
    ]


@router.patch("/{item_id}", status_code=200)
def resolve_quarantine(
    item_id: str,
    body:    QuarantineResolveRequest,
    db=Depends(get_db),
    rag=Depends(get_rag_store),
):
    """
    Resolve a quarantine item.

    resolution options:
      approved  — accept the auto-transformed record as-is
      corrected — accept with corrections provided in corrected_record
      rejected  — discard the record

    Approved and corrected resolutions are stored back into the RAG store
    as human-approved examples (confidence = 1.0), the highest trust level.
    """
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT source_record, transformed, retrieval_level
            FROM quarantine_queue
            WHERE id = %s AND reviewed = FALSE
            """,
            (item_id,),
        )
        row = cur.fetchone()

    if not row:
        raise HTTPException(
            404, f"Item '{item_id}' not found or already reviewed."
        )

    source_record, transformed, retrieval_level = row
    final_record = body.corrected_record or transformed

    if body.resolution in ("approved", "corrected"):
        result = rag.store_example(
            source_record=source_record,
            field_mapping={},
            transformed_record=final_record,
            metadata={
                "asset_class": final_record.get("asset_class"),
                "currency":    final_record.get("currency"),
                "domicile":    final_record.get("domicile"),
            },
            confidence=1.0,
            human_approved=True,
        )
        rag_action = result.action
    else:
        rag_action = "none"

    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE quarantine_queue
            SET reviewed = TRUE, reviewed_at = %s, resolution = %s
            WHERE id = %s
            """,
            (datetime.now(timezone.utc), body.resolution, item_id),
        )
    db.commit()

    return {
        "id":          item_id,
        "resolution":  body.resolution,
        "rag_updated": body.resolution in ("approved", "corrected"),
        "rag_action":  rag_action,
    }
