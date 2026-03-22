# Smart Routing — Project Summary

LLM-based data transformation pipeline with RAG + metadata retrieval, automated validation, and a quarantine queue for low-confidence outputs.

---

## Architecture (high level)

```
Client file (CSV / Excel / PDF)
        │
        ▼
┌─────────────────────────────────────────────────┐
│                  FastAPI                         │
│  POST /transform  →  async job (202 Accepted)   │
│  GET  /jobs/{id}  →  status + results           │
│  GET  /quarantine →  failed records             │
│  PATCH /quarantine/{id} → resolve + RAG update  │
└───────────────────────┬─────────────────────────┘
                        │
              Background job runner
                        │
        ┌───────────────▼────────────────┐
        │        Pipeline stages          │
        │  1. Ingest (CSV/Excel/PDF)      │
        │  2. Schema detection (LLM)      │
        │  3. Client inference (LLM)      │
        │  4. RAG retrieval (pgvector)    │
        │     L1 full → L5 cold start     │
        │  5. Transform (Claude)          │
        │  6. Auto-validate (5 checks)    │
        │  7. Confidence gate             │
        │     ✓ → FundGuard + RAG store  │
        │     ✗ → quarantine queue        │
        └─────────────────────────────────┘
                        │
              Postgres + pgvector
          (jobs · examples · quarantine)
```

---

## How RAG is implemented

RAG backs **LLM-based transformation** of source records into FundGuard-shaped JSON. Past **source → transformed** pairs are stored as vectors; at inference time similar examples are retrieved and injected into the prompt.

### 1. Embeddings and query text

- **`rag/embedder.py`**: OpenAI `text-embedding-3-small` (1536 dimensions, from `config.EMBED_MODEL`).
- **`serialize_record`**: Non-empty fields as `key: value`, joined with ` | `; optionally a mapping line so similar schemas cluster in embedding space.

### 2. Storage (index)

- **`RAGStore`** (`rag/store.py`): Writes rows to Postgres — source text, embedding, field mapping, transformed output, metadata (e.g. client/format/asset class), confidence, human approval, versioning via content hash.
- Only **active** rows participate in retrieval (`is_active = TRUE`).

### 3. Retrieval (two-phase + fallback)

- **`RAGRetriever`** (`rag/retriever.py`):
  1. **Query vector**: `embed(serialize_record(source_record))`.
  2. **Phase 1 (filter)**: SQL `WHERE` on `confidence_score`, `is_active`, optional `was_human_approved`, and **metadata filters** depending on the fallback level.
  3. **Phase 2 (rank)**: **pgvector** cosine distance — `ORDER BY embedding <=> query_vector`, `LIMIT top_k`. Similarity reported as `1 - (embedding <=> vector)`.

**Fallback levels** (`FALLBACK_LEVELS`): Try strict metadata first (e.g. client + format + asset class), then relax step by step, ending at **pure vector** (no metadata filters). The first level that returns at least `min_results` wins; otherwise it falls through to level 5.

### 4. Augmented generation

- **`RAGTransformer`** (`agent/transformer_rag.py`):
  1. `RAGRetriever.retrieve(...)`.
  2. `build_rag_prompt` (`rag/prompt_builder.py`): retrieval level/name, confidence-specific instructions, retrieved examples (with similarity), optional pattern hints from `extract_patterns`, plus mapping and source record.
  3. **Anthropic Claude** (`claude-opus-4-5`) produces JSON. Low retrieval levels can add flags (e.g. level ≥ 4 suggests manual review).

### 5. Closing the loop

- **`api/background.py`**: After transform + validation, **high-confidence** auto-approvals (`report.score >= 0.90`) can **`rag_store.store_example`**.
- **`api/routes/quarantine.py`**: Resolutions **approved** / **corrected** call **`store_example`** so human fixes feed RAG.

### 6. Retrieval quality elsewhere

- **`agent/validator_auto.py`**: Applies a **retrieval-level penalty** to overall confidence (level 5 = weakest).
- **`retrieval_level`** is stored on quarantine rows and returned in API payloads.

**One-liner:** Embeddings are **OpenAI**; the vector store is **Postgres + pgvector**; retrieval is **filtered SQL + cosine nearest neighbors** with a **5-step metadata fallback**; generation is **Claude** with prompts built in **`build_rag_prompt`**.

---

## RAG store update logic

| Scenario | Action |
|----------|--------|
| Brand new record | Insert at v1 |
| Human-approved supersedes auto | Replace (soft-delete old, insert v2) |
| Auto with higher score supersedes auto | Replace |
| Incoming is lower quality | Skip — existing record kept |

Superseded versions are preserved (`is_active = FALSE`) for audit. Only `is_active = TRUE` rows participate in retrieval.

---

## Important features

### API and operations

| Area | Features |
|------|----------|
| **HTTP API (FastAPI)** | Async jobs: **POST `/transform`** (202 + `job_id`), **GET `/jobs/{id}`** for status and results, **GET `/quarantine`**, **PATCH `/quarantine/{id}`** to resolve items. OpenAPI at `/docs`. |
| **Background processing** | Work runs off the event loop (`asyncio.to_thread`) so blocking DB/LLM work does not stall the server. |
| **Optional webhook** | If `webhook_url` is supplied, a POST is sent when the job finishes (success or failure). |
| **Docker** | `docker-compose` for Postgres (with pgvector) and full stack; local `uvicorn` + `psql` migrations also documented in README. |

### Ingestion and understanding the file

- **Formats:** **CSV**, **Excel** (`.xlsx`/`.xls` — largest sheet chosen), **PDF** (table extraction).
- **Schema detection:** LLM-driven **field mapping** from source columns to the target schema.
- **Client inference:** Optional **LLM inference of `client_id`** when not provided in form metadata.

### RAG (summary)

- **Embeddings:** OpenAI **`text-embedding-3-small`**.
- **Store:** Postgres **`pgvector`** with metadata, confidence, human approval, versioning and soft-delete.
- **Retrieval:** **Five fallback levels** from strict metadata to pure vector; **cosine distance** within filtered sets.
- **Prompting:** Retrieved examples + retrieval quality + pattern hints → **Claude**; stricter rules when retrieval is weak.
- **Learning loop:** High-scoring auto-approvals seed RAG; quarantine **approve/correct** updates the store with insert/replace/skip rules.

### Transformation and validation

- **Core model:** **Anthropic Claude** produces structured JSON per row.
- **Auto-validator (5 checks):** (1) **Pydantic** FundGuard schema, (2) **required fields**, (3) **business rules** (NAV bands, dates, etc.), (4) **heuristic anomalies** vs source, (5) **LLM self-review** (skipped if earlier checks fail).
- **Retrieval-aware score:** RAG level 1–5 feeds a **retrieval confidence** term in the weighted score.
- **Dynamic thresholds:** `agent/threshold_policy.py` — adjusts bar by **NAV size**, **known vs unknown client**, **trusted-client** list, **asset class** (e.g. fixed income + missing ISIN).

### Confidence, quarantine, and outcomes

- **Per-row result:** `approved` vs **quarantined** based on score vs threshold; outputs include **confidence**, **flags**, **retrieval_level**.
- **Quarantine queue:** Persisted in Postgres.
- **Job aggregates:** Totals, pass rate, per-row details in completed job payload.

### Data and configuration

- **Postgres:** Jobs, transformation examples (vectors), quarantine — **migrations** in `migrations/`.
- **Env:** `POSTGRES_DSN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`; default threshold **0.82**, overridable per request via **`confidence_threshold`**.

### Tests

- **Pytest** in `tests/` — store, retriever fallback, validator, API.

---

## What the system does end-to-end

**File ingest → schema detection → RAG + Claude transform → multi-check validation + dynamic threshold → approve or quarantine → optional RAG updates and webhooks.**

For setup, API examples, and project file layout, see the repository **README.md**.
