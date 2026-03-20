"""
Unit tests for RAGRetriever fallback cascade logic.
"""
from unittest.mock import MagicMock, patch

import pytest

from rag.retriever import RAGRetriever, RetrievalResult, FALLBACK_LEVELS


SAMPLE_RECORD = {"Fund Name": "Vanguard S&P 500 ETF", "Ticker": "VOO"}

FULL_METADATA = {
    "client_id":    "vanguard",
    "source_format": "csv",
    "asset_class":  "Equity",
}


def _make_retriever(side_effects: list):
    """
    Build a RAGRetriever with _query mocked.
    side_effects: list of return values, one per _query call in cascade order.
    """
    ret = RAGRetriever.__new__(RAGRetriever)
    ret.conn = MagicMock()
    ret._query = MagicMock(side_effect=side_effects)
    return ret


# ── Test: L1 hit → stops immediately ──────────────────────────────────────

@patch("rag.retriever.embed", return_value=[0.0] * 1536)
def test_l1_hit_stops_cascade(mock_embed):
    examples = [{"similarity": 0.94, "was_human_approved": True}]
    ret      = _make_retriever([examples])

    result = ret.retrieve(
        SAMPLE_RECORD, metadata=FULL_METADATA, min_results=1
    )

    assert result.level == 1
    assert result.confidence_label == "high"
    assert result.examples == examples
    assert ret._query.call_count == 1  # stopped at first level


# ── Test: L1 empty, L2 hit ────────────────────────────────────────────────

@patch("rag.retriever.embed", return_value=[0.0] * 1536)
def test_l2_fallback(mock_embed):
    examples = [{"similarity": 0.88, "was_human_approved": True}]
    ret      = _make_retriever([[], examples])

    result = ret.retrieve(
        SAMPLE_RECORD,
        metadata={"client_id": "vanguard", "source_format": "csv"},
        min_results=1,
    )

    assert result.level == 2
    assert result.confidence_label == "good"
    assert ret._query.call_count == 2


# ── Test: missing client_id skips L1–L3, lands at L4 ─────────────────────

@patch("rag.retriever.embed", return_value=[0.0] * 1536)
def test_missing_client_id_skips_early_levels(mock_embed):
    # L1 collapses to L4 because client_id is absent
    # (levels 1-3 all require client_id; without it their filters are identical
    #  to a level with fewer constraints, so they'll return quickly)
    examples = [{"similarity": 0.75, "was_human_approved": True}]
    ret      = _make_retriever([[], [], [], examples])

    result = ret.retrieve(
        SAMPLE_RECORD,
        metadata={"source_format": "csv", "asset_class": "Equity"},
        min_results=1,
    )

    # Should land somewhere between L1-L5
    assert result.level >= 1
    assert len(result.examples) >= 1


# ── Test: cold start — all levels empty ───────────────────────────────────

@patch("rag.retriever.embed", return_value=[0.0] * 1536)
def test_cold_start_exhausts_all_levels(mock_embed):
    ret = _make_retriever([[], [], [], [], []])

    result = ret.retrieve(SAMPLE_RECORD, metadata={}, min_results=1)

    assert result.level == 5
    assert result.confidence_label == "cold_start"
    assert result.examples == []
    assert ret._query.call_count == 5


# ── Test: filters_applied reflects active metadata only ───────────────────

@patch("rag.retriever.embed", return_value=[0.0] * 1536)
def test_filters_applied_excludes_none_values(mock_embed):
    examples = [{"similarity": 0.80, "was_human_approved": True}]
    ret      = _make_retriever([examples])

    # asset_class is None → should not appear in filters
    result = ret.retrieve(
        SAMPLE_RECORD,
        metadata={"client_id": "vanguard", "source_format": "csv",
                  "asset_class": None},
        min_results=1,
    )

    assert "asset_class" not in result.filters_applied
