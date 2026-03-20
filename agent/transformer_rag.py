import json
import anthropic

from rag.retriever import RAGRetriever, RetrievalResult
from rag.prompt_builder import build_rag_prompt


class RAGTransformer:
    """
    Transforms a single source record using RAG-augmented prompting.

    Retrieval is attempted at up to 5 fallback levels (most specific →
    pure vector) so the system always produces a result even when metadata
    is sparse or the client is brand new.
    """

    def __init__(self, schema_mapping: dict, metadata: dict):
        self.client    = anthropic.Anthropic()
        self.mapping   = schema_mapping.get("mapping", {})
        self.metadata  = metadata
        self.retriever = RAGRetriever()

    def transform_record(
        self, record: dict
    ) -> tuple[dict, list[str], RetrievalResult]:
        """
        Returns:
            transformed_dict  — FundGuard-schema dict (without _flags key)
            flags             — list of data-quality warnings
            retrieval         — full RetrievalResult for logging / confidence gating
        """
        retrieval = self.retriever.retrieve(
            source_record=record,
            metadata=self.metadata,
            approved_only=True,
            min_results=1,
        )

        prompt = build_rag_prompt(record, self.mapping, retrieval)

        msg = self.client.messages.create(
            model="claude-opus-4-5",
            max_tokens=1000,
            messages=[{"role": "user", "content": prompt}],
        )

        result = self._parse_json(msg.content[0].text)
        flags  = result.pop("_flags", [])
        result.pop("_retrieval_level", None)

        # Escalate automatically when retrieval quality is low
        if retrieval.level >= 4 and not flags:
            flags.append(
                f"low-confidence retrieval (level {retrieval.level}): "
                "manual check recommended"
            )

        return result, flags, retrieval

    def transform_batch(
        self, records: list[dict]
    ) -> list[tuple[dict, list[str], RetrievalResult]]:
        """Transform a list of records sequentially."""
        results = []
        for i, record in enumerate(records):
            print(f"  Transforming record {i + 1}/{len(records)}…")
            results.append(self.transform_record(record))
        return results

    def close(self):
        self.retriever.close()

    @staticmethod
    def _parse_json(text: str) -> dict:
        text = text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
