"""
Unit tests for AutoValidator — each check tested in isolation.
"""
from unittest.mock import MagicMock, patch

import pytest

from agent.validator_auto import AutoValidator
from agent.confidence import AUTO_APPROVE_THRESHOLD

VALID_TRANSFORMED = {
    "fund_id":    "VOO",
    "fund_name":  "Vanguard S&P 500 ETF",
    "isin":       None,
    "nav":        "512.80",
    "nav_date":   "2026-03-15",
    "currency":   "USD",
    "shares_outstanding": "2100000",
    "asset_class": "Equity",
    "domicile":   "US",
    "manager_name": "Vanguard Group",
}

VALID_SOURCE = {
    "Fund Name":  "Vanguard S&P 500 ETF",
    "Ticker":     "VOO",
    "Price USD":  "$512.80",
    "Trade Date": "03/15/2026",
    "Shares":     "2,100,000",
}


# ── Happy path ────────────────────────────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(True, []))
def test_valid_record_passes(mock_llm):
    v      = AutoValidator(threshold=AUTO_APPROVE_THRESHOLD)
    report = v.validate(VALID_TRANSFORMED, VALID_SOURCE, retrieval_level=1)
    assert report.passed
    assert report.score > AUTO_APPROVE_THRESHOLD
    assert report.flags == []


# ── Pydantic failure ──────────────────────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(True, []))
def test_invalid_currency_fails_pydantic(mock_llm):
    bad = {**VALID_TRANSFORMED, "currency": "US"}   # too short
    v   = AutoValidator()
    report = v.validate(bad, VALID_SOURCE, retrieval_level=1)
    assert not report.checks["pydantic_valid"]
    assert any("currency" in f for f in report.flags)


# ── Required field missing ────────────────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(True, []))
def test_missing_nav_fails_required(mock_llm):
    bad = {**VALID_TRANSFORMED, "nav": None}
    v   = AutoValidator()
    report = v.validate(bad, VALID_SOURCE, retrieval_level=1)
    assert not report.checks["required_fields"]
    assert any("nav" in f for f in report.flags)


# ── Business rule: NAV out of range ───────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(True, []))
def test_nav_out_of_range_fails_business_rules(mock_llm):
    bad = {**VALID_TRANSFORMED, "nav": "0.001"}   # below NAV_MIN
    v   = AutoValidator()
    report = v.validate(bad, VALID_SOURCE, retrieval_level=1)
    assert not report.checks["business_rules"]
    assert any("range" in f for f in report.flags)


# ── Retrieval level penalty ───────────────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(True, []))
def test_cold_start_retrieval_reduces_score(mock_llm):
    v       = AutoValidator(threshold=0.50)  # low threshold to isolate penalty
    l1_rep  = v.validate(VALID_TRANSFORMED, VALID_SOURCE, retrieval_level=1)
    l5_rep  = v.validate(VALID_TRANSFORMED, VALID_SOURCE, retrieval_level=5)
    assert l1_rep.score > l5_rep.score


# ── LLM self-review failure ───────────────────────────────────────────────

@patch.object(AutoValidator, "_llm_review", return_value=(False, ["nav seems wrong"]))
def test_llm_review_failure_reduces_score(mock_llm):
    v      = AutoValidator(threshold=0.50)
    report = v.validate(VALID_TRANSFORMED, VALID_SOURCE, retrieval_level=1)
    assert not report.checks["llm_self_review"]
    assert "nav seems wrong" in report.flags
