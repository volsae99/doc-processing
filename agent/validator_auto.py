import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import anthropic
from pydantic import ValidationError

from agent.confidence import ConfidenceReport, WEIGHTS, AUTO_APPROVE_THRESHOLD
from models.fundguard import FundGuardRecord

REQUIRED_FIELDS   = ["fund_id", "fund_name", "nav", "nav_date", "currency"]
NAV_MIN           = Decimal("0.01")
NAV_MAX           = Decimal("100_000")
DATE_WINDOW_DAYS  = 5 * 365

_SELF_REVIEW_PROMPT = """
You are a data quality auditor for a financial data pipeline.

Review this transformed FundGuard record against the source row it came from.
Respond ONLY with JSON — no markdown fences:
{{"ok": true/false, "issues": ["issue description", ...]}}

SOURCE ROW:
{source}

TRANSFORMED RECORD:
{transformed}

Flag anything suspicious: impossible values, unit mismatches (e.g. cents vs
dollars), mismatched currencies, truncated fund names, wrong date formats, etc.
If everything looks correct, return {{"ok": true, "issues": []}}.
"""


class AutoValidator:
    def __init__(self, threshold: float = AUTO_APPROVE_THRESHOLD):
        self.threshold = threshold
        self._llm      = anthropic.Anthropic()

    def validate(
        self,
        transformed:     dict,
        source_record:   dict,
        retrieval_level: int = 5,
    ) -> ConfidenceReport:
        checks: dict[str, bool] = {}
        flags:  list[str]       = []

        # 1. Pydantic schema
        ok, errs = self._pydantic(transformed)
        checks["pydantic_valid"] = ok
        flags.extend(errs)

        # 2. Required fields non-null
        ok, errs = self._required(transformed)
        checks["required_fields"] = ok
        flags.extend(errs)

        # 3. Business rules
        ok, errs = self._business_rules(transformed)
        checks["business_rules"] = ok
        flags.extend(errs)

        # 4. Anomaly detection
        ok, errs = self._anomalies(transformed, source_record)
        checks["anomaly_free"] = ok
        flags.extend(errs)

        # 5. LLM self-review (skip if earlier checks already failed — saves tokens)
        if all([checks["pydantic_valid"], checks["required_fields"],
                checks["business_rules"]]):
            ok, errs = self._llm_review(transformed, source_record)
        else:
            ok, errs = False, ["skipped: upstream checks failed"]
        checks["llm_self_review"] = ok
        flags.extend(errs)

        # 6. Retrieval confidence penalty
        retrieval_scores = {1: 1.0, 2: 0.9, 3: 0.7, 4: 0.5, 5: 0.2}
        ret_score = retrieval_scores.get(retrieval_level, 0.2)
        checks["retrieval_confidence"] = ret_score >= 0.7

        score = (
            WEIGHTS["pydantic_valid"]       * (1.0 if checks["pydantic_valid"]       else 0.0) +
            WEIGHTS["required_fields"]      * (1.0 if checks["required_fields"]      else 0.0) +
            WEIGHTS["business_rules"]       * (1.0 if checks["business_rules"]       else 0.0) +
            WEIGHTS["anomaly_free"]         * (1.0 if checks["anomaly_free"]         else 0.0) +
            WEIGHTS["llm_self_review"]      * (1.0 if checks["llm_self_review"]      else 0.0) +
            WEIGHTS["retrieval_confidence"] * ret_score
        )

        return ConfidenceReport(
            score=round(score, 3),
            passed=score >= self.threshold,
            checks=checks,
            flags=flags,
            retrieval_level=retrieval_level,
        )

    # ── Individual checks ─────────────────────────────────────────────────

    def _pydantic(self, data: dict) -> tuple[bool, list[str]]:
        try:
            FundGuardRecord(**data)
            return True, []
        except ValidationError as e:
            return False, [
                f"schema: {'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                for err in e.errors()
            ]

    def _required(self, data: dict) -> tuple[bool, list[str]]:
        missing = [
            f for f in REQUIRED_FIELDS
            if not data.get(f) or str(data[f]).strip().lower() in ("", "null", "none")
        ]
        return not missing, [f"missing required field: {f}" for f in missing]

    def _business_rules(self, data: dict) -> tuple[bool, list[str]]:
        flags = []

        # NAV range
        try:
            nav = Decimal(str(data.get("nav", 0)))
            if not (NAV_MIN <= nav <= NAV_MAX):
                flags.append(f"nav out of plausible range: {nav}")
        except InvalidOperation:
            flags.append(f"nav not parseable as decimal: {data.get('nav')!r}")

        # Currency format
        ccy = str(data.get("currency", ""))
        if not re.fullmatch(r"[A-Z]{3}", ccy):
            flags.append(f"invalid currency: {ccy!r}")

        # Date plausibility
        nav_date = data.get("nav_date")
        if nav_date:
            try:
                parsed = datetime.strptime(str(nav_date), "%Y-%m-%d").date()
                if abs((parsed - date.today()).days) > DATE_WINDOW_DAYS:
                    flags.append(f"nav_date suspiciously far from today: {nav_date}")
            except ValueError:
                flags.append(f"nav_date not YYYY-MM-DD: {nav_date!r}")

        # ISIN format
        isin = data.get("isin")
        if isin and not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", str(isin)):
            flags.append(f"malformed ISIN: {isin!r}")

        # fund_id should look like an ID, not a name
        fund_id = str(data.get("fund_id", ""))
        if len(fund_id) > 20 or (" " in fund_id.strip() and len(fund_id) > 10):
            flags.append(f"fund_id looks like a name: {fund_id!r}")

        return not flags, flags

    def _anomalies(
        self, data: dict, source: dict
    ) -> tuple[bool, list[str]]:
        flags      = []
        source_str = " ".join(str(v) for v in source.values())

        # NAV value should appear (after stripping symbols) in source
        nav_str = str(data.get("nav", ""))
        if nav_str:
            cleaned_source = re.sub(r"[$,€£\s]", "", source_str)
            if nav_str not in cleaned_source:
                flags.append(
                    f"transformed nav {nav_str!r} not traceable to source row"
                )

        # Fund name words should appear in source
        name   = str(data.get("fund_name", "")).lower()
        words  = [w for w in name.split()[:2] if len(w) > 3]
        if words and not any(w in source_str.lower() for w in words):
            flags.append(
                f"fund_name {name!r} words not found in source row"
            )

        return not flags, flags

    def _llm_review(
        self, transformed: dict, source: dict
    ) -> tuple[bool, list[str]]:
        try:
            msg = self._llm.messages.create(
                model="claude-opus-4-5",
                max_tokens=300,
                messages=[{
                    "role": "user",
                    "content": _SELF_REVIEW_PROMPT.format(
                        source=json.dumps(source, default=str),
                        transformed=json.dumps(transformed, default=str),
                    ),
                }],
            )
            raw = msg.content[0].text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1].lstrip("json").strip()
            result = json.loads(raw)
            return result.get("ok", False), result.get("issues", [])
        except Exception as exc:
            return False, [f"self-review error: {exc}"]
