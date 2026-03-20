# Smart Routing — Data Transformation API

LLM-based data transformation pipeline with RAG + metadata retrieval,
automated validation, and a quarantine queue for low-confidence outputs.

---

## Architecture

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

## Quick start

```bash
# 1. Clone and configure
cp .env.example .env
# edit .env with your API keys and DB connection string

# 2. Start Postgres with pgvector
docker compose up postgres -d

# 3. Run migrations
psql "$POSTGRES_DSN" -f migrations/001_initial_schema.sql

# 4. Install dependencies
pip install -r requirements.txt

# 5. Start the API
uvicorn api.main:app --reload
# → http://localhost:8000
# → http://localhost:8000/docs  (interactive API docs)
```

Or run everything with Docker Compose:

```bash
docker compose up --build
```

---

## API usage

### Submit a file

```bash
curl -X POST http://localhost:8000/transform \
  -F "file=@vanguard_funds.csv" \
  -F "client_id=vanguard" \
  -F "asset_class=Equity" \
  -F "confidence_threshold=0.82" \
  -F "webhook_url=https://your-app.com/hooks/done"
```

Response (HTTP 202):
```json
{
  "job_id": "abc-123",
  "status": "pending",
  "message": "Job accepted. Poll poll_url for results.",
  "poll_url": "http://localhost:8000/jobs/abc-123"
}
```

### Poll for results

```bash
curl http://localhost:8000/jobs/abc-123
```

### View quarantined records

```bash
curl http://localhost:8000/quarantine
```

### Resolve a quarantined record

```bash
# Approve as-is
curl -X PATCH http://localhost:8000/quarantine/{item_id} \
  -H "Content-Type: application/json" \
  -d '{"resolution": "approved"}'

# Approve with correction (feeds corrected record into RAG store)
curl -X PATCH http://localhost:8000/quarantine/{item_id} \
  -H "Content-Type: application/json" \
  -d '{
    "resolution": "corrected",
    "corrected_record": {
      "fund_id": "VOO",
      "nav": "512.80",
      "nav_date": "2026-03-15",
      "currency": "USD"
    }
  }'
```

---

## Running tests

```bash
pytest tests/ -v
```

---

## Project structure

```
smart_routing/
├── api/
│   ├── main.py              FastAPI app + lifespan
│   ├── schemas.py           Pydantic request/response models
│   ├── dependencies.py      Shared DI (DB, singletons)
│   ├── background.py        Async job runner
│   └── routes/
│       ├── transform.py     POST /transform
│       ├── jobs.py          GET  /jobs/{id}
│       └── quarantine.py    GET/PATCH /quarantine
├── agent/
│   ├── ingestion.py         CSV / Excel / PDF parser
│   ├── schema_detector.py   LLM schema + client inference
│   ├── transformer_rag.py   RAG-augmented LLM transformer
│   ├── validator_auto.py    5-check automated validator
│   ├── confidence.py        ConfidenceReport + weights
│   ├── quarantine.py        Quarantine queue writer
│   └── threshold_policy.py  Dynamic confidence thresholds
├── rag/
│   ├── embedder.py          OpenAI embedding + serialisation
│   ├── retriever.py         5-level fallback retriever
│   ├── store.py             Insert / replace / skip logic
│   └── prompt_builder.py    RAG-augmented prompt assembly
├── models/
│   └── fundguard.py         FundGuard Pydantic schema
├── migrations/
│   └── 001_initial_schema.sql
├── tests/
│   ├── test_store.py
│   ├── test_retriever.py
│   ├── test_validator.py
│   └── test_api.py
├── config.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── .env.example
```

---

## Configuration

| Variable | Description |
|---|---|
| `POSTGRES_DSN` | Full Postgres connection string |
| `ANTHROPIC_API_KEY` | Claude API key (transformation + self-review) |
| `OPENAI_API_KEY` | OpenAI key (embeddings only) |

Confidence threshold defaults to `0.82`. Override per-request via
`confidence_threshold` form field, or tune per client/asset class in
`agent/threshold_policy.py`.

---

## RAG store update logic

| Scenario | Action |
|---|---|
| Brand new record | Insert at v1 |
| Human-approved supersedes auto | Replace (soft-delete old, insert v2) |
| Auto with higher score supersedes auto | Replace |
| Incoming is lower quality | Skip — existing record kept |

All superseded versions are preserved (`is_active = FALSE`) for audit.
Only `is_active = TRUE` rows participate in retrieval.
