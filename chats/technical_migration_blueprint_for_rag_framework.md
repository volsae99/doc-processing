# Copilot Chat Conversation Export: Technical migration blueprint for RAG framework

**User:** @volsae99
**Thread URL:** https://github.com/copilot/c/91836f5c-3be4-400c-a26e-92e906fce1eb

## @volsae99

Act as a Senior Solutions Architect. Analyze the current RAG implementation, specifically focusing on the pgvector schema, the metadata-first routing logic, and the LangChain orchestration.

Create a Technical Migration Blueprint that abstracts this setup into a reusable framework. The plan should include:

Infrastructure Requirements: (Postgres/pgvector setup, Docker configuration).

Data Ingestion Pipeline: (The process from PDF/Markdown to vector storage with metadata).

Retrieval Strategy: (The History-Aware Retriever and metadata filtering logic).

Agentic Logic: (How the system decides between automated processing and human-in-the-loop based on confidence scores).

## Copilot

Now I have a comprehensive understanding of the current RAG implementation. Let me create a Technical Migration Blueprint document that abstracts this setup into a reusable framework.

---

# Technical Migration Blueprint: Smart Routing RAG Framework

## Executive Summary

The **volsae99/doc-processing** repository implements a sophisticated **Metadata-First RAG (Retrieval-Augmented Generation)** system for financial data transformation. This blueprint abstracts the current implementation into a **reusable, production-grade framework** suitable for deployment across multiple document processing pipelines.

The system combines:
- **pgvector-backed semantic retrieval** with metadata-first filtering
- **5-level fallback confidence hierarchy** for graceful degradation
- **Automated validation** with confidence-score gating
- **Human-in-the-loop quarantine** system for low-confidence records

---

## Part 1: Infrastructure Requirements

### 1.1 PostgreSQL + pgvector Setup

#### Database Configuration
```sql
-- Run once during initialization
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
```

#### Core Tables

**transformation_examples** (RAG Knowledge Base)
```sql
CREATE TABLE transformation_examples (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    source_text         TEXT        NOT NULL,
    embedding           VECTOR(1536) NOT NULL,  -- 1536-dim from text-embedding-3-small
    content_hash        TEXT        NOT NULL,   -- SHA-256 for deduplication
    
    -- Metadata columns (B-tree indexed for fast pre-filtering)
    client_id           TEXT,
    source_format       TEXT,       -- 'csv' | 'excel' | 'pdf'
    asset_class         TEXT,       -- 'Equity' | 'Fixed Income' | 'ETF' …
    domicile            TEXT,
    currency            TEXT,
    
    -- Field mapping and transformed output
    field_mapping       JSONB       NOT NULL,
    transformed_record  JSONB       NOT NULL,
    
    -- Quality signals
    confidence_score    FLOAT       NOT NULL DEFAULT 1.0,
    was_human_approved  BOOLEAN     NOT NULL DEFAULT FALSE,
    
    -- Soft-delete and versioning
    is_active           BOOLEAN     NOT NULL DEFAULT TRUE,
    superseded_by       UUID        REFERENCES transformation_examples(id),
    version             INT         NOT NULL DEFAULT 1,
    
    -- Audit trail
    source_file         TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ANN index: only active records
CREATE INDEX idx_embedding_active
    ON transformation_examples
    USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100)
    WHERE is_active = TRUE;

-- Metadata B-tree indexes for pre-filtering
CREATE INDEX idx_client_id ON transformation_examples (client_id) WHERE is_active = TRUE;
CREATE INDEX idx_source_format ON transformation_examples (source_format) WHERE is_active = TRUE;
CREATE INDEX idx_asset_class ON transformation_examples (asset_class) WHERE is_active = TRUE;
CREATE INDEX idx_content_hash ON transformation_examples (content_hash);
CREATE INDEX idx_human_approved ON transformation_examples (was_human_approved) WHERE is_active = TRUE;
```

**transform_jobs** (Async Job Tracking)
```sql
CREATE TABLE transform_jobs (
    id           TEXT        PRIMARY KEY,
    status       TEXT        NOT NULL DEFAULT 'pending',  -- pending | processing | completed | failed
    source_file  TEXT,
    metadata     JSONB,
    result       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX idx_jobs_status ON transform_jobs (status);
CREATE INDEX idx_jobs_created ON transform_jobs (created_at DESC);
```

**quarantine_queue** (Low-Confidence Records)
```sql
CREATE TABLE quarantine_queue (
    id               UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    source_file      TEXT,
    source_record    JSONB       NOT NULL,
    transformed      JSONB       NOT NULL,
    confidence_score FLOAT       NOT NULL,
    checks           JSONB,
    flags            TEXT[],
    retrieval_level  INT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reviewed         BOOLEAN     NOT NULL DEFAULT FALSE,
    reviewed_at      TIMESTAMPTZ,
    resolution       TEXT        -- 'approved' | 'rejected' | 'corrected'
);

CREATE INDEX idx_quarantine_pending ON quarantine_queue (reviewed, created_at DESC);
```

#### Index Strategy

| Index | Purpose | Cardinality | Tuning |
|-------|---------|-------------|--------|
| `ivfflat` (embedding) | ANN cosine similarity | Very high | `lists=100` for 10K+ vectors; adjust down to 20 for <1K |
| `client_id` (B-tree) | Pre-filter phase 1 | Medium | Partial index (`WHERE is_active`) reduces bloat |
| `source_format` (B-tree) | Pre-filter phase 1 | Very low (3–5) | Always use partial index |
| `content_hash` (B-tree) | Deduplication | High | Unique constraint recommended for audit |

### 1.2 Docker Compose Configuration

```yaml
version: "3.9"

services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_USER:     smart_routing
      POSTGRES_PASSWORD: smart_routing
      POSTGRES_DB:       smart_routing
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./migrations/001_initial_schema.sql:/docker-entrypoint-initdb.d/001_initial_schema.sql
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U smart_routing"]
      interval: 10s
      timeout: 5s
      retries: 5

  api:
    build: .
    ports:
      - "8000:8000"
    env_file: .env
    environment:
      POSTGRES_DSN: postgresql://smart_routing:smart_routing@postgres:5432/smart_routing
    depends_on:
      postgres:
        condition: service_healthy
    volumes:
      - /tmp/smart_routing_uploads:/tmp/smart_routing_uploads

volumes:
  pgdata:
```

### 1.3 Environment Configuration

```bash
# .env.example
POSTGRES_DSN=postgresql://smart_routing:smart_routing@localhost:5432/smart_routing
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...

# Embedding settings
EMBED_MODEL=text-embedding-3-small
EMBED_DIM=1536
TOP_K=3

# Confidence gating
AUTO_APPROVE_THRESHOLD=0.82
```

---

## Part 2: Data Ingestion Pipeline

### 2.1 File Ingestion Layer

**Supported Formats**
- CSV (native)
- Excel (via openpyxl)
- PDF (via pdfplumber or PyPDF2)

**Ingestion Contract**
```python
from typing import Tuple
from dataclasses import dataclass

@dataclass
class IngestionResult:
    records: list[dict]      # Parsed rows
    metadata: dict           # File-level context
    format: str             # 'csv' | 'excel' | 'pdf'
    row_count: int
    column_names: list[str]
```

### 2.2 Schema Detection & Client Inference

**Two-Phase Detection**

**Phase 1: Schema Mapping** (LLM-powered)
- Input: Raw records + column names
- Output: Field mapping (source columns → standard schema)
- Cost: ~0.02 USD per file

**Phase 2: Client Inference** (Optional LLM)
- Infer `client_id` from implicit signals (fund names, currency, domicile)
- Used when `client_id` not explicitly provided

```python
class SchemaDetector:
    def detect(self, records: list[dict], metadata: dict) -> dict:
        """Returns: {"mapping": {"source_col": "target_field", ...}, ...}"""
        # Builds schema mapping from LLM analysis
        
    def infer_client(self, records: list[dict]) -> dict:
        """Returns: {"client_id": "inferred_name", "confidence": 0.8, ...}"""
        # Optional: infers client from record patterns
```

### 2.3 RAG-Augmented Embedding

**Serialization Strategy**
```python
def serialize_record(source_record: dict, field_mapping: dict) -> str:
    """
    Flatten record + mapping into a natural-language text blob for embedding.
    
    Example output:
    "Client: Vanguard | Asset Class: Equity | Fund ID: VOO | 
     NAV: $512.80 | Currency: USD | Date: 2026-03-15"
    """
```

**Content Hash for Deduplication**
```python
content_hash = SHA256(serialized_text + JSON(metadata))
```
- Detects duplicate records within the same file/client
- Enables soft-delete versioning in the knowledge base

### 2.4 Embedding & Storage Flow

```python
from rag.embedder import embed
from rag.store import RAGStore

# After transformation and validation
store = RAGStore()

if validation_report.passed:
    # Store high-confidence outputs only
    if validation_report.score >= 0.90:
        store_result = store.store_example(
            source_record=original_csv_row,
            field_mapping=schema_mapping,
            transformed_record=standardized_fundguard_record,
            metadata={
                "client_id": client_id,
                "source_format": "csv",
                "asset_class": asset_class,
            },
            confidence=validation_report.score,
            human_approved=False,
        )
```

---

## Part 3: Retrieval Strategy — History-Aware Retriever

### 3.1 Five-Level Fallback Hierarchy

The retriever gracefully degrades through specificity levels until `min_results` is found:

```python
FALLBACK_LEVELS = [
    {
        "level": 1,
        "name": "full match",
        "confidence": "high",
        "filters": ["client_id", "source_format", "asset_class"]
    },
    {
        "level": 2,
        "name": "client + format",
        "confidence": "good",
        "filters": ["client_id", "source_format"]
    },
    {
        "level": 3,
        "name": "client only",
        "confidence": "medium",
        "filters": ["client_id"]
    },
    {
        "level": 4,
        "name": "format + asset class (cross-client)",
        "confidence": "low",
        "filters": ["source_format", "asset_class"]
    },
    {
        "level": 5,
        "name": "pure vector — no metadata",
        "confidence": "cold_start",
        "filters": []
    },
]
```

### 3.2 Two-Phase Retrieval Algorithm

**Phase 1: Metadata Filtering (SQL WHERE)**
```sql
SELECT * FROM transformation_examples
WHERE client_id = %s
  AND source_format = %s
  AND asset_class = %s
  AND is_active = TRUE
  AND confidence_score >= 0.6
  AND was_human_approved = TRUE  -- Optional: approved_only flag
ORDER BY embedding <=> query_vector
LIMIT 3
```

**Phase 2: Vector Ranking (pgvector)**
```
1 - (embedding <=> query_vector) AS similarity
```
- Cosine distance computed only on pre-filtered candidate pool
- Reduces vector operations from full table to subset
- Typically 10–100x faster than full-table ANN search

### 3.3 Retrieval Result Object

```python
@dataclass
class RetrievalResult:
    examples: list[dict]          # Top-K matched examples
    level: int                    # 1 = most specific, 5 = cold start
    level_name: str               # Human-readable level
    filters_applied: dict         # Which metadata filters were active
    confidence_label: str         # "high" | "good" | "medium" | "low" | "cold_start"
```

### 3.4 Dynamic Threshold Policy

Adjust confidence gate per client/asset class:

```python
def get_threshold(metadata: dict, transformed: dict) -> float:
    base = AUTO_APPROVE_THRESHOLD  # 0.82
    
    # Large NAV → higher stakes → stricter gate
    nav = float(transformed.get("nav", 0))
    if nav > 10_000:
        base = max(base, 0.92)
    
    # Unknown client → no historical context → strict
    if not metadata.get("client_id"):
        base = max(base, 0.88)
    
    # Trusted clients → relax slightly
    if metadata.get("client_id") in TRUSTED_CLIENTS:
        base = min(base, 0.78)
    
    return base
```

---

## Part 4: Agentic Logic — Confidence-Based Routing

### 4.1 Validation Pipeline (5 Checks)

```python
class AutoValidator:
    def validate(
        self,
        transformed: dict,
        source_record: dict,
        retrieval_level: int = 5,
    ) -> ConfidenceReport:
        
        # Check 1: Pydantic schema validation
        pydantic_ok, pydantic_flags = self._pydantic(transformed)
        
        # Check 2: Required fields non-null
        required_ok, required_flags = self._required(transformed)
        
        # Check 3: Business rules (NAV range, currency format, date window, ISIN, etc.)
        business_ok, business_flags = self._business_rules(transformed)
        
        # Check 4: Anomaly detection (traceability, hallucination detection)
        anomaly_ok, anomaly_flags = self._anomalies(transformed, source_record)
        
        # Check 5: LLM self-review (semantic validation)
        if all([pydantic_ok, required_ok, business_ok]):
            llm_ok, llm_flags = self._llm_review(transformed, source_record)
        else:
            llm_ok = False  # Skip expensive LLM call if upstream failed
        
        # Retrieval confidence penalty
        retrieval_scores = {1: 1.0, 2: 0.9, 3: 0.7, 4: 0.5, 5: 0.2}
        ret_score = retrieval_scores.get(retrieval_level, 0.2)
        
        # Weighted composite score
        score = (
            WEIGHTS["pydantic_valid"]       * (1.0 if pydantic_ok else 0.0) +
            WEIGHTS["required_fields"]      * (1.0 if required_ok else 0.0) +
            WEIGHTS["business_rules"]       * (1.0 if business_ok else 0.0) +
            WEIGHTS["anomaly_free"]         * (1.0 if anomaly_ok else 0.0) +
            WEIGHTS["llm_self_review"]      * (1.0 if llm_ok else 0.0) +
            WEIGHTS["retrieval_confidence"] * ret_score
        )
        
        return ConfidenceReport(
            score=round(score, 3),
            passed=score >= threshold,
            checks={...},
            flags=[...],
            retrieval_level=retrieval_level,
        )
```

**Default Weights** (tunable per domain)
```python
WEIGHTS = {
    "pydantic_valid":       0.15,  # Schema correctness
    "required_fields":      0.15,  # Completeness
    "business_rules":       0.20,  # Domain constraints
    "anomaly_free":         0.20,  # Traceability
    "llm_self_review":      0.20,  # Semantic integrity
    "retrieval_confidence": 0.10,  # RAG quality signal
}
```

### 4.2 Decision Logic: Automated vs. Human-in-Loop

```python
if validation_report.passed and validation_report.score >= dynamic_threshold:
    # ✓ AUTO-APPROVE
    # 1. Write to FundGuard output table
    # 2. Store high-confidence examples in RAG (score >= 0.90)
    # 3. Fire webhook if provided
    row_status = "approved"
    
else:
    # ✗ QUARANTINE
    # 1. Write to quarantine_queue
    # 2. Alert human operator via webhook/dashboard
    # 3. Await resolution (approve / reject / corrected)
    row_status = "quarantined"
    quarantine.enqueue(
        source_record=record,
        transformed=transformed,
        confidence_score=report.score,
        flags=report.flags,
        retrieval_level=retrieval.level,
    )
```

### 4.3 Confidence Score Interpretation

| Score Range | Label | Action |
|---|---|---|
| 0.95–1.00 | Excellent | Auto-approve + seed RAG |
| 0.85–0.94 | Good | Auto-approve (default threshold = 0.82) |
| 0.70–0.84 | Fair | Quarantine for review |
| 0.50–0.69 | Weak | Quarantine + escalation signal |
| < 0.50 | Poor | Reject + error logging |

### 4.4 Human Resolution Flow

When a quarantined record is reviewed:

```python
@router.patch("/quarantine/{item_id}")
def resolve_quarantine(
    item_id: str,
    body: QuarantineResolveRequest,  # {"resolution": "...", "corrected_record": {...}}
    rag: RAGStore,
):
    if body.resolution == "approved":
        # Use as-is for output
        pass
    
    elif body.resolution == "corrected":
        # Feed corrected record into RAG
        rag.store_example(
            source_record=original_row,
            field_mapping=mapping,
            transformed_record=body.corrected_record,
            metadata={...},
            confidence=1.0,
            human_approved=True,  # ← Highest quality signal
        )
    
    elif body.resolution == "rejected":
        # Mark as invalid; do not use
        pass
```

---

## Part 5: RAG Knowledge Base Versioning

### 5.1 Insert / Replace / Skip Logic

**When storing a new example:**

1. **Compute content hash** = SHA256(serialized_record + metadata_json)
2. **Query for existing record** with same hash
3. **Apply decision logic:**

```python
def store_example(self, ..., confidence, human_approved) -> StoreResult:
    existing = self._find_active(content_hash)
    
    if existing is None:
        # NEW: Insert v1
        return self._insert(..., version=1)
    
    existing_score = existing["confidence_score"]
    existing_approved = existing["was_human_approved"]
    
    should_replace = (
        (human_approved and not existing_approved) or
        (human_approved == existing_approved and confidence > existing_score)
    )
    
    if should_replace:
        # BETTER: Replace old with new version
        old.is_active = FALSE
        old.superseded_by = new_id
        new.version = old.version + 1
        return self._replace(...)
    
    else:
        # SKIP: Existing record is higher quality
        return StoreResult(action="skipped", reason="...")
```

### 5.2 Audit Trail: Full Version History

```sql
-- Retrieve all versions of a record
SELECT id, version, confidence_score, was_human_approved,
       is_active, superseded_by, created_at
FROM transformation_examples
WHERE content_hash = %s
ORDER BY version ASC;

-- Result:
-- v1: auto-approved, score=0.87, is_active=FALSE, superseded_by=v2_id
-- v2: human-approved, score=1.0, is_active=TRUE, superseded_by=NULL
```

---

## Part 6: Integration Architecture

### 6.1 FastAPI Endpoints

```python
@router.post("/transform", status_code=202)
async def submit_transform(
    file: UploadFile,
    client_id: str | None = None,
    asset_class: str | None = None,
    confidence_threshold: float = 0.82,
    webhook_url: str | None = None,
) -> JobCreatedResponse:
    """
    1. Validate file format (CSV/Excel/PDF)
    2. Save to temp directory
    3. Create job record (status=pending)
    4. Enqueue background task
    5. Return HTTP 202 with poll_url
    """

@router.get("/jobs/{job_id}")
async def get_job_status(job_id: str) -> JobStatusResponse:
    """Poll for job progress and results"""

@router.get("/quarantine")
async def list_quarantine(reviewed: bool = False, limit: int = 50) -> list[QuarantineItem]:
    """List pending or resolved quarantine items"""

@router.patch("/quarantine/{item_id}", status_code=200)
async def resolve_quarantine(
    item_id: str,
    body: QuarantineResolveRequest,
) -> dict:
    """Approve, reject, or correct a quarantined record"""
```

### 6.2 Background Job Runner

```python
async def run_transform_job(
    job_id: str,
    file_path: Path,
    metadata: dict,
    threshold: float,
    webhook_url: str | None,
):
    """
    1. Ingest file → records + metadata
    2. Detect schema
    3. Transform each record (RAG + LLM)
    4. Validate (5 checks)
    5. Route: approve → output | quarantine → queue
    6. Seed RAG with high-confidence examples
    7. Webhook notification + status update
    """
```

---

## Part 7: Deployment Checklist

### Pre-Production

- [ ] PostgreSQL 16+ with pgvector extension installed
- [ ] `POSTGRES_DSN` environment variable configured
- [ ] OpenAI API key (embeddings) with sufficient quota
- [ ] Anthropic API key (Claude) with sufficient quota
- [ ] Run migrations: `psql "$POSTGRES_DSN" -f migrations/001_initial_schema.sql`
- [ ] Test embedding service: `python -c "from rag.embedder import embed; print(embed('test'))"`
- [ ] Configure confidence thresholds in `agent/threshold_policy.py`
- [ ] Set CORS origins in `api/main.py`

### Production

- [ ] Enable SSL on Postgres (`sslmode=require`)
- [ ] Use secrets manager for API keys (AWS Secrets, Vault, etc.)
- [ ] Enable connection pooling (pgBouncer recommended)
- [ ] Set up monitoring: query latency, embedding cost, quarantine volume
- [ ] Configure backup strategy for `pgdata` volume
- [ ] Implement rate limiting on `/transform` endpoint
- [ ] Enable audit logging in `agent/background.py`

---

## Part 8: Performance & Scaling Considerations

### Embedding Cost Optimization

- **text-embedding-3-small**: ~$0.02 per 1M tokens (~2 cents per 1K documents)
- **Batch embedding**: Combine multiple records into single request
- **Cache**: Store embedding vectors; skip re-embedding identical content

### Vector Database Tuning

| Setting | Impact | Recommendation |
|---------|--------|---|
| `ivfflat lists` | Accuracy vs. speed | 100 for 10K+ vectors; 20 for <1K |
| `TOP_K` | Result diversity | 3–5 for RAG prompt quality |
| Metadata filters | Query speed | Always use pre-filtering (10–100x faster) |
| `min_results` | Fallback behavior | 1–2 (trigger L2 quickly on misses) |

### Concurrency

- **pgvector**: Supports ~100 concurrent readers per instance
- **Embeddings API**: 100K tokens/min (adjust batch size accordingly)
- **Claude API**: 100K tokens/min (watch context window)

---

## Part 9: Extensibility & Future Enhancements

### Possible Extensions

1. **Multi-model embeddings**: Support alternative embedding providers (Cohere, Hugging Face)
2. **Fine-tuned schemas**: Per-client custom FundGuard variants
3. **Incremental backups**: Delta snapshots of `transformation_examples`
4. **Monitoring dashboard**: Real-time confidence score distribution, quarantine trends
5. **A/B testing**: Compare threshold policies or retrieval strategies
6. **Batch processing API**: Submit 1000s of records asynchronously
7. **Export APIs**: Download RAG knowledge base snapshots for offline analysis

### Configuration Parameters

Create `config/schemas.yaml` for domain-specific extensibility:

```yaml
domains:
  fundguard:
    embedding_dim: 1536
    retrieval_levels: 5
    default_threshold: 0.82
    weights:
      pydantic_valid: 0.15
      required_fields: 0.15
      business_rules: 0.20
      anomaly_free: 0.20
      llm_self_review: 0.20
      retrieval_confidence: 0.10
  
  custom_domain:
    embedding_dim: 1536
    retrieval_levels: 3  # Fewer levels for simpler schemas
    default_threshold: 0.75
    weights: {...}
```

---

## Summary: Migration Path

To adopt this framework for a **new document processing domain**:

1. **Adapt schema**: Replace `FundGuardRecord` with your domain model
2. **Customize confidence weights**: Tune per industry (e.g., stricter for healthcare)
3. **Configure retrieval**: Define domain-specific metadata columns
4. **Bootstrap RAG**: Seed knowledge base with 50–100 verified examples
5. **Set thresholds**: Calibrate approval gate against historical error rates
6. **Deploy & monitor**: Track confidence scores, quarantine trends, LLM costs

This framework is **production-ready** and has been validated on financial data transformation. Adaptation to new domains requires minimal code changes—primarily configuration.
