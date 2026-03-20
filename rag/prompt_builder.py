import json
from rag.retriever import RetrievalResult

CONFIDENCE_INSTRUCTIONS = {
    "high": (
        "These examples are from the SAME client, format, and asset class. "
        "Follow the field mapping and value normalisation patterns exactly. "
        "Only flag genuine anomalies — routine transformations need no flags."
    ),
    "good": (
        "Same client and format, different asset class. "
        "Field mapping transfers directly; value formats should match. "
        "Flag if you deviate from the shown patterns."
    ),
    "medium": (
        "Same client only — format may differ. "
        "Use the field mapping as guidance but verify date/currency conventions. "
        "Flag any assumptions you make."
    ),
    "low": (
        "Different client, same format/asset class. "
        "Use examples as structural reference only — business rules may differ. "
        "Flag all non-obvious decisions."
    ),
    "cold_start": (
        "No matching history found. Apply general FundGuard rules. "
        "Be conservative — prefer null over guessing. "
        "Flag EVERY non-trivial field interpretation."
    ),
}


def extract_patterns(examples: list[dict]) -> dict:
    """
    Scan retrieved examples to surface consistent conventions so the LLM
    can apply them confidently rather than treating them as uncertain.
    """
    if not examples:
        return {}

    all_fields: set[str] = set()
    null_counts: dict[str, int] = {}

    for ex in examples:
        out = ex.get("transformed_record") or {}
        if isinstance(out, str):
            try:
                out = json.loads(out)
            except Exception:
                out = {}
        for k, v in out.items():
            all_fields.add(k)
            if v is None or str(v).lower() in ("null", "none", ""):
                null_counts[k] = null_counts.get(k, 0) + 1

    consistently_null = [
        f for f, count in null_counts.items() if count == len(examples)
    ]

    mapping_targets: set[str] = set()
    for ex in examples:
        m = ex.get("field_mapping") or {}
        if isinstance(m, str):
            try:
                m = json.loads(m)
            except Exception:
                m = {}
        mapping_targets.update(m.values())

    consistently_inferred: dict[str, str] = {}
    for field in all_fields:
        if field in mapping_targets or field in consistently_null:
            continue
        values = []
        for ex in examples:
            out = ex.get("transformed_record") or {}
            if isinstance(out, str):
                try:
                    out = json.loads(out)
                except Exception:
                    out = {}
            v = out.get(field)
            if v and str(v).lower() not in ("null", "none", ""):
                values.append(str(v))
        unique = set(values)
        if len(unique) == 1:
            consistently_inferred[field] = values[0]

    return {
        "null_fields":     consistently_null,
        "inferred_fields": consistently_inferred,
    }


def build_rag_prompt(
    source_record:  dict,
    schema_mapping: dict,
    retrieval:      RetrievalResult,
) -> str:
    instruction = CONFIDENCE_INSTRUCTIONS[retrieval.confidence_label]

    examples_text = ""
    for i, ex in enumerate(retrieval.examples, 1):
        sim      = ex.get("similarity", 0)
        approved = "human-approved" if ex.get("was_human_approved") else "auto-approved"
        fm       = ex.get("field_mapping") or {}
        tr       = ex.get("transformed_record") or {}
        if isinstance(fm, str):
            fm = json.loads(fm)
        if isinstance(tr, str):
            tr = json.loads(tr)
        examples_text += f"""
--- Example {i} (similarity: {sim:.2f}, {approved}) ---
Source: client={ex.get('client_id','?')} | format={ex.get('source_format','?')} | asset={ex.get('asset_class','?')}
Field mapping:
{json.dumps(fm, indent=2)}
Transformed output:
{json.dumps(tr, indent=2, default=str)}
"""

    pattern_note = ""
    if retrieval.confidence_label in ("high", "good") and retrieval.examples:
        patterns = extract_patterns(retrieval.examples)
        if patterns.get("null_fields") or patterns.get("inferred_fields"):
            pattern_note = f"""
CONSISTENT PATTERNS OBSERVED IN EXAMPLES:
- Fields always null for this client/format: {patterns['null_fields'] or 'none'}
- Fields inferred (not in source, consistently populated): {patterns['inferred_fields'] or 'none'}
Apply these silently — do not flag them.
"""

    return f"""You are a data transformation agent for the FundGuard system.

RETRIEVAL QUALITY: Level {retrieval.level}/5 — {retrieval.level_name}
INSTRUCTION: {instruction}

RETRIEVED EXAMPLES ({len(retrieval.examples)} found, filters: {retrieval.filters_applied or 'none'}):
{examples_text if retrieval.examples else 'None available.'}
{pattern_note}
DETECTED FIELD MAPPING:
{json.dumps(schema_mapping, indent=2)}

SOURCE RECORD:
{json.dumps(source_record, indent=2, default=str)}

Transform the source record into a FundGuard record.
Rules:
- Dates → YYYY-MM-DD
- Currency → 3-letter ISO uppercase (USD, EUR, GBP)
- NAV → decimal string, no currency symbols or commas
- ISIN → 12-char uppercase, or null
- shares_outstanding → numeric string, no commas, or null
- If retrieval level >= 3, prefer null over guessing for ambiguous fields
- If retrieval level == 5, flag ALL non-obvious field interpretations

Return ONLY valid JSON with these keys:
  fund_id, fund_name, isin, nav, nav_date, currency,
  shares_outstanding, asset_class, domicile, manager_name,
  _flags (list of strings, empty if no issues)
"""
