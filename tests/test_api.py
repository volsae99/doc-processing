"""
Integration tests for FastAPI endpoints using TestClient.
DB and pipeline calls are mocked so no real Postgres or LLM is needed.
"""
import json
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


# ── /health ───────────────────────────────────────────────────────────────

def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ── POST /transform ───────────────────────────────────────────────────────

@patch("api.routes.transform.asyncio.create_task")
@patch("api.routes.transform.get_db")
def test_submit_transform_csv(mock_db, mock_task):
    mock_conn   = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = lambda s: mock_cursor
    mock_cursor.__exit__  = MagicMock(return_value=False)
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = iter([mock_conn])

    csv_content = b"Fund Name,Ticker,Price USD\nVanguard S&P 500,VOO,$512.80\n"
    r = client.post(
        "/transform",
        files={"file": ("test.csv", BytesIO(csv_content), "text/csv")},
        data={"client_id": "vanguard", "asset_class": "Equity"},
    )

    assert r.status_code == 202
    body = r.json()
    assert "job_id" in body
    assert body["status"] == "pending"
    assert "/jobs/" in body["poll_url"]


def test_submit_transform_unsupported_format():
    r = client.post(
        "/transform",
        files={"file": ("test.txt", BytesIO(b"hello"), "text/plain")},
    )
    assert r.status_code == 422


# ── GET /jobs/{job_id} ────────────────────────────────────────────────────

@patch("api.routes.jobs.get_db")
def test_get_job_not_found(mock_db):
    mock_conn   = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = lambda s: mock_cursor
    mock_cursor.__exit__  = MagicMock(return_value=False)
    mock_cursor.fetchone.return_value = None
    mock_conn.cursor.return_value     = mock_cursor
    mock_db.return_value = iter([mock_conn])

    r = client.get("/jobs/nonexistent-id")
    assert r.status_code == 404


@patch("api.routes.jobs.get_db")
def test_get_job_completed(mock_db):
    from datetime import datetime, timezone

    now    = datetime.now(timezone.utc)
    result = {
        "total": 2, "approved": 2, "quarantined": 0, "pass_rate": 1.0,
        "records": [
            {"row": 0, "status": "approved", "data": {},
             "confidence": 0.95, "flags": [], "retrieval_level": 1},
        ],
    }

    mock_conn   = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = lambda s: mock_cursor
    mock_cursor.__exit__  = MagicMock(return_value=False)
    mock_cursor.fetchone.return_value = (
        "uuid-001", "completed", "test.csv", {}, result, None, now, now
    )
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = iter([mock_conn])

    r = client.get("/jobs/uuid-001")
    assert r.status_code == 200
    body = r.json()
    assert body["status"]    == "completed"
    assert body["approved"]  == 2
    assert body["pass_rate"] == 1.0


# ── GET /quarantine ───────────────────────────────────────────────────────

@patch("api.routes.quarantine.get_db")
def test_list_quarantine_empty(mock_db):
    mock_conn   = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = lambda s: mock_cursor
    mock_cursor.__exit__  = MagicMock(return_value=False)
    mock_cursor.fetchall.return_value = []
    mock_conn.cursor.return_value     = mock_cursor
    mock_db.return_value = iter([mock_conn])

    r = client.get("/quarantine")
    assert r.status_code == 200
    assert r.json() == []
