from openai import OpenAI
from config import EMBED_MODEL

_client = OpenAI()


def embed(text: str) -> list[float]:
    """Return a 1536-dim embedding vector for any text string."""
    response = _client.embeddings.create(
        model=EMBED_MODEL,
        input=text.replace("\n", " "),
    )
    return response.data[0].embedding


def serialize_record(record: dict, mapping: dict | None = None) -> str:
    """
    Convert a source record (and optionally its field mapping) into a
    single searchable string for embedding.

    Including field names AND values means records from similar clients
    with similar schemas cluster together in vector space.
    """
    parts = [f"{k}: {v}" for k, v in record.items() if v]

    if mapping:
        map_parts = [f"{src} -> {tgt}" for src, tgt in mapping.items()]
        parts.append("mapping: " + ", ".join(map_parts))

    return " | ".join(parts)
