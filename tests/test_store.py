"""
Unit tests for RAGStore insert / replace / skip logic.

These tests mock the DB and embedding calls so they run without
a real Postgres instance or OpenAI key.
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from rag.store import RAGStore, StoreResult


# ── Fixtures ──────────────────────────────────────────────────────────────

SAMPLE_SOURCE = {
    "Fund Name":  "Vanguard S&P 500 ETF",
    "Ticker":     "VOO",
    "Price USD":  "$512.80",
    "Trade Date": "03/15/2026",
}

SAMPLE_MAPPING = {
    "Fund Name":  "fund_name",
    "Ticker":     "fund_id",
    "Price USD":  "nav",
    "Trade Date": "nav_date",
}

SAMPLE_TRANSFORMED = {
    "fund_id":    "VOO",
    "fund_name":  "Vanguard S&P 500 ETF",
    "nav":        "512.80",
    "nav_date":   "2026-03-15",
    "currency":   "USD",
    "asset_class": "Equity",
}

SAMPLE_META = {
    "client_id":    "vanguard",
    "source_format": "csv",
    "asset_class":  "Equity",
}


def _make_store(existing=None):
    """Build a RAGStore with all external calls mocked."""
    store        = RAGStore.__new__(RAGStore)
    store.conn   = MagicMock()

    cursor       = MagicMock()
    cursor.__enter__ = lambda s: cursor
    cursor.__exit__  = MagicMock(return_value=False)
    store.conn.cursor.return_value = cursor
    cursor.fetchone.return_value   = existing

    return store, cursor


# ── Test: brand new record → inserted ─────────────────────────────────────

@patch("rag.store.embed", return_value=[0.1] * 1536)
def test_insert_new_record(mock_embed):
    store, cursor = _make_store(existing=None)

    with patch.object(store, "_find_active", return_value=None), \
         patch.object(store, "_insert", return_value=StoreResult(
             action="inserted", new_id="uuid-001",
             replaced_id=None, reason="New record (v1, score=0.94)"
         )) as mock_insert:

        result = store.store_example(
            SAMPLE_SOURCE, SAMPLE_MAPPING, SAMPLE_TRANSFORMED,
            SAMPLE_META, confidence=0.94, human_approved=False,
        )

    assert result.action == "inserted"
    assert result.new_id == "uuid-001"
    mock_insert.assert_called_once()


# ── Test: human correction supersedes auto record → replaced ──────────────

@patch("rag.store.embed", return_value=[0.1] * 1536)
def test_replace_with_human_approved(mock_embed):
    existing = {
        "id": "uuid-001",
        "confidence_score": 0.94,
        "was_human_approved": False,
        "version": 1,
    }
    store, _ = _make_store(existing)

    with patch.object(store, "_find_active", return_value=existing), \
         patch.object(store, "_replace", return_value=StoreResult(
             action="replaced", new_id="uuid-002",
             replaced_id="uuid-001",
             reason="Replaced v1 with v2 (score=1.00, human=True)"
         )) as mock_replace:

        result = store.store_example(
            SAMPLE_SOURCE, SAMPLE_MAPPING, SAMPLE_TRANSFORMED,
            SAMPLE_META, confidence=1.0, human_approved=True,
        )

    assert result.action == "replaced"
    assert result.replaced_id == "uuid-001"
    assert result.new_id == "uuid-002"
    mock_replace.assert_called_once()


# ── Test: lower quality auto run → skipped ────────────────────────────────

@patch("rag.store.embed", return_value=[0.1] * 1536)
def test_skip_lower_quality(mock_embed):
    existing = {
        "id": "uuid-002",
        "confidence_score": 1.0,
        "was_human_approved": True,
        "version": 2,
    }
    store, _ = _make_store(existing)

    with patch.object(store, "_find_active", return_value=existing):
        result = store.store_example(
            SAMPLE_SOURCE, SAMPLE_MAPPING, SAMPLE_TRANSFORMED,
            SAMPLE_META, confidence=0.82, human_approved=False,
        )

    assert result.action == "skipped"
    assert result.new_id is None
    assert "higher quality" in result.reason


# ── Test: same tier but higher score → replaced ───────────────────────────

@patch("rag.store.embed", return_value=[0.1] * 1536)
def test_replace_same_tier_higher_score(mock_embed):
    existing = {
        "id": "uuid-003",
        "confidence_score": 0.85,
        "was_human_approved": False,
        "version": 1,
    }
    store, _ = _make_store(existing)

    with patch.object(store, "_find_active", return_value=existing), \
         patch.object(store, "_replace", return_value=StoreResult(
             action="replaced", new_id="uuid-004",
             replaced_id="uuid-003",
             reason="Replaced v1 with v2 (score=0.93, human=False)"
         )) as mock_replace:

        result = store.store_example(
            SAMPLE_SOURCE, SAMPLE_MAPPING, SAMPLE_TRANSFORMED,
            SAMPLE_META, confidence=0.93, human_approved=False,
        )

    assert result.action == "replaced"
    mock_replace.assert_called_once()
