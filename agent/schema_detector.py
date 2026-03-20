import json
import anthropic

_DETECT_PROMPT = """
You are a data engineering expert. Analyse this sample data and return a JSON
mapping from SOURCE column names to TARGET FundGuard fields.

TARGET FIELDS:
  fund_id, fund_name, isin, nav, nav_date, currency,
  shares_outstanding, asset_class, domicile, manager_name

SOURCE COLUMNS: {columns}
SAMPLE ROWS (first 3):
{sample}

Return ONLY valid JSON in this exact format — no markdown fences:
{{
  "mapping": {{
    "source_col": "target_field",
    ...
  }},
  "unmapped_source": ["col1"],
  "unmapped_target": ["field1"],
  "confidence": 0.92,
  "notes": "Any ambiguities or assumptions"
}}
"""

_CLIENT_PROMPT = """
Look at these column names and sample values and identify the data provider / client.
Common known providers: Vanguard, BlackRock, Fidelity, State Street, JPMorgan.

Column names: {columns}
Sample row: {sample}

Return ONLY valid JSON — no markdown fences:
{{"client_id": "vanguard" | null, "confidence": 0.0, "reasoning": "..."}}

If unsure, return null for client_id rather than guessing.
"""


class SchemaDetector:
    def __init__(self):
        self.client = anthropic.Anthropic()

    def detect(self, records: list[dict], meta: dict) -> dict:
        """Detect field mapping between source columns and FundGuard target schema."""
        columns = list(records[0].keys()) if records else []
        sample  = json.dumps(records[:3], indent=2, default=str)

        msg = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            messages=[{
                "role": "user",
                "content": _DETECT_PROMPT.format(columns=columns, sample=sample),
            }],
        )
        return self._parse_json(msg.content[0].text)

    def infer_client(self, records: list[dict]) -> dict:
        """
        Attempt to identify the client from column names and data patterns.
        Only accepts inferences with >= 80% confidence.
        """
        columns = list(records[0].keys()) if records else []
        sample  = json.dumps(records[0], default=str) if records else "{}"

        msg = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=200,
            messages=[{
                "role": "user",
                "content": _CLIENT_PROMPT.format(columns=columns, sample=sample),
            }],
        )
        result = self._parse_json(msg.content[0].text)

        # Only trust high-confidence inferences
        if result.get("confidence", 0) < 0.80:
            result["client_id"] = None
        return result

    @staticmethod
    def _parse_json(text: str) -> dict:
        text = text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
