from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    pending    = "pending"
    processing = "processing"
    completed  = "completed"
    failed     = "failed"


class JobCreatedResponse(BaseModel):
    job_id:   str
    status:   JobStatus
    message:  str
    poll_url: str


class RecordResult(BaseModel):
    row:             int
    status:          str        # "approved" | "quarantined"
    data:            dict[str, Any]
    confidence:      float
    flags:           list[str]
    retrieval_level: int


class JobResultResponse(BaseModel):
    job_id:       str
    status:       JobStatus
    source_file:  str
    created_at:   datetime
    completed_at: Optional[datetime]
    total:        int
    approved:     int
    quarantined:  int
    pass_rate:    float
    records:      list[RecordResult]
    error:        Optional[str] = None


class QuarantineItem(BaseModel):
    id:               str
    source_file:      str
    source_record:    dict
    transformed:      dict
    confidence_score: float
    flags:            list[str]
    retrieval_level:  int
    created_at:       datetime
    reviewed:         bool


class QuarantineResolveRequest(BaseModel):
    resolution:       str = Field(..., pattern="^(approved|rejected|corrected)$")
    corrected_record: Optional[dict] = None
