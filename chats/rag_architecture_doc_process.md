# Copilot Chat Conversation Export: RAG architecture - doc process

**User:** @volsae99
**Thread URL:** https://github.com/copilot/c/32b8566c-89d1-4258-9ea5-b5905558f06c

## @volsae99

what can i do with copilot

## Copilot

GitHub Copilot is an AI coding assistant that helps you write code faster and with less effort. Here's what you can do with it:

## Core Features

You can use Copilot to:

- **Get code suggestions** as you type in your IDE
- **Chat with Copilot** to get help with your code
- **Ask for help using the command line** through GitHub CLI
- **Organize and share context** with Copilot Spaces to get more relevant answers
- **Generate pull request descriptions** automatically
- **Work on code changes** and create pull requests for you to review (available in Copilot Pro+, Copilot Business, and Copilot Enterprise)

## Where You Can Use Copilot

- Your IDE
- GitHub Mobile (as a chat interface)
- Windows Terminal Canary (through Terminal Chat)
- The command line (through GitHub CLI)
- The GitHub website

## Copilot Plans

- **Copilot Free**: Explore core features at no cost
- **Copilot Pro or Pro+**: Full access to premium features and more generous usage limits
- **Copilot Business**: For organizations
- **Copilot Enterprise**: For enterprises
- **Free access**: Available to students, teachers, and open source maintainers

For more detailed information about features, see [GitHub Copilot features](https://docs.github.com/en/copilot/about-github-copilot/github-copilot-features).

## @volsae99

explain how RAG integration works in the project

## Copilot

Based on the code analysis, here's how **RAG (Retrieval-Augmented Generation) integration** works in your `doc-processing` project:

## RAG Architecture Overview

The project uses RAG to improve document transformation accuracy by retrieving similar past transformations and using them to augment Claude's prompts.

### Key Components

**1. Vector Storage (`rag/store.py`)**
- Stores transformation examples in PostgreSQL with **pgvector** for semantic search
- Each example includes:
  - Source text and its embedding (1536-dim OpenAI vectors)
  - Field mappings and transformed records
  - Metadata (client_id, source_format, asset_class, domicile, currency)
  - Confidence scores and human-approval status
  - Version history for audit trails

```python
# Embedding generation for stored examples
embedding = embed(source_text)
# Stored alongside the transformation record in pgvector column
```

**2. Embedding (`rag/embedder.py`)**
- Uses OpenAI's embedding model to vectorize records
- Serializes records intelligently by combining field names and values with mappings:
  ```python
  "field_name: value | mapping: src -> tgt"
  ```
  This ensures similar clients with similar schemas cluster together

**3. Retrieval (`rag/retriever.py`)**
- Implements a **5-level fallback strategy** for robustness:
  1. Client + asset class + exact format match
  2. Client + asset class (flexible format)
  3. Asset class + domicile (broader scope)
  4. Asset class alone
  5. Pure vector similarity (fallback for new clients)
  
- Only retrieves examples marked as `is_active = TRUE`
- Can filter by human-approved examples only

**4. Transformation (`agent/transformer_rag.py`)**
- The `RAGTransformer` class orchestrates the flow:
  1. Retrieves similar past transformations via `RAGRetriever`
  2. Builds a RAG-augmented prompt using `build_rag_prompt()`
  3. Sends the prompt + examples to Claude Opus 4.5
  4. Claude uses the examples as context to transform the record
  5. Returns transformed data + quality flags

### Smart Example Management

The project implements intelligent versioning in the RAG store:

| Scenario | Action |
|----------|--------|
| **New record** | Insert at v1 |
| **Human-approved beats auto** | Replace (soft-delete old, insert v2) |
| **Auto with higher score beats auto** | Replace |
| **Lower quality incoming** | Skip (keep existing) |

All superseded versions are preserved (`is_active = FALSE`) for audit compliance.

### Confidence & Routing

- Each transformation gets a **confidence score**
- If retrieval quality is low or confidence is below threshold (default 0.82), records are escalated to a **quarantine queue** for manual review
- Human corrections are automatically captured and become high-quality training examples for future transformations

This creates a **self-improving loop**: Every manual correction strengthens the RAG knowledge base for similar future documents.

## @volsae99

explain how RAG-augmented prompt is improved with retrieved similar past transformations with examples 

## Copilot

Perfect! Here's a detailed breakdown of how the RAG-augmented prompt is improved with retrieved similar transformations:

## The `build_rag_prompt` Function

The prompt builder integrates retrieved examples at multiple levels to enhance Claude's ability to transform records accurately:

### 1. **Retrieval Quality Tier (Confidence Instructions)**

First, the prompt adapts instructions based on retrieval quality:

```python
instruction = CONFIDENCE_INSTRUCTIONS[retrieval.confidence_label]
```

Different retrieval levels (1-5, where 1 is best) get different instructions—more restrictive guidance when retrieval is weaker, allowing more inference when examples are abundant and similar.

### 2. **Example Embedding in Prompt**

For each retrieved example, the prompt includes:

```
--- Example 1 (similarity: 0.89, human-approved) ---
Source: client=ACME Fund | format=CSV | asset=Equity
Field mapping:
{
  "Fund Name": "fund_name",
  "NAV": "nav",
  ...
}
Transformed output:
{
  "fund_id": "ACME_001",
  "fund_name": "ACME Global Equity",
  "nav": "1234.50",
  ...
}
```

**Key details included:**
- **Similarity score** (0.89 = very similar) helps Claude weight the example appropriately
- **Human-approved vs. auto-approved** labels indicate example reliability
- **Client, format, asset class** provide context about which examples match best
- **Full field mappings** show how source fields map to FundGuard schema
- **Transformed output** demonstrates the exact desired output format

### 3. **Pattern Extraction (The Secret Sauce)**

When retrieval quality is high/good, the system analyzes examples to find **consistent patterns**:

```python
patterns = extract_patterns(retrieval.examples)
```

This extracts:

```python
{
  "null_fields": ["risk_rating", "fund_manager_contact"],
  "inferred_fields": {"domicile": "US", "currency": "USD"}
}
```

Then includes a pattern note in the prompt:

```
CONSISTENT PATTERNS OBSERVED IN EXAMPLES:
- Fields always null for this client/format: ['risk_rating', 'fund_manager_contact']
- Fields inferred (not in source, consistently populated): {'domicile': 'US', 'currency': 'USD'}
Apply these silently — do not flag them.
```

**Why this matters:** Claude learns that:
- Certain fields should stay null for this client (no need to hallucinate)
- Certain fields are implied/constant (applies consistently without flagging as data quality issues)

### 4. **Adaptive Transformation Rules**

The prompt adjusts rules based on retrieval level:

```python
- If retrieval level >= 3, prefer null over guessing for ambiguous fields
- If retrieval level == 5, flag ALL non-obvious field interpretations
```

**Example:**
- **Level 1-2 (good matches):** Trust the patterns, apply inferrences silently
- **Level 3-4 (sparse matches):** Conservative—only fill fields explicitly in source
- **Level 5 (new client):** Flag everything ambiguous for human review

## Complete Example Flow

**Incoming record:**
```json
{
  "Fund Name": "Growth Tech Fund",
  "NAV Price": "2500.00",
  "Fund Code": "GTF_001"
}
```

**Retrieved examples (3 found, all from same client, similarity 0.92+):**
- All consistently map `Fund Code` → `fund_id`
- All extract `Fund Name` → `fund_name`
- All populate `domicile: "US"` and `currency: "USD"` even though source doesn't have them

**Pattern analysis discovers:**
- `domicile` and `currency` are **inferred fields** (never in source, always the same)
- `isin` is always **null** for this client format

**Final prompt instruction:**
```
CONSISTENT PATTERNS OBSERVED IN EXAMPLES:
- Fields always null: ['isin', 'risk_rating']
- Fields inferred: {'domicile': 'US', 'currency': 'USD'}
Apply these silently.
```

**Result:** Claude produces:
```json
{
  "fund_id": "GTF_001",
  "fund_name": "Growth Tech Fund",
  "nav": "2500.00",
  "currency": "USD",    ← inferred, not flagged
  "domicile": "US",     ← inferred, not flagged
  "isin": null,         ← consistently null, not flagged
  "asset_class": "Equity",
  "_flags": []          ← clean transformation
}
```

---

## Why This Improves Transformation Quality

1. **In-context learning** — Claude sees real examples it should emulate
2. **Consistency detection** — Automatically applies patterns without false flags
3. **Confidence-aware** — Tightens rules when examples are weak/sparse
4. **Audit trail** — Human reviewers see which examples influenced the decision
5. **Self-improving** — Each human correction becomes a new high-quality example

## @volsae99

provide more details on how Postgres database is setup.  touch on hash column role

## Copilot

Perfect! Here's a detailed breakdown of the PostgreSQL database setup:

## Database Schema Overview

The project uses PostgreSQL with three main tables and the `pgvector` extension for vector similarity search:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "pgcrypto";   -- for gen_random_uuid()
```

---

## Main Table: `transformation_examples` (RAG Knowledge Base)

This is the core of the RAG system. Each row represents a successful transformation example.

### Column Structure

```sql
CREATE TABLE transformation_examples (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    source_text         TEXT        NOT NULL,
    embedding           VECTOR(1536) NOT NULL,
    content_hash        TEXT        NOT NULL,
    
    -- Metadata for filtering
    client_id           TEXT,
    source_format       TEXT,        -- 'csv' | 'excel' | 'pdf'
    asset_class         TEXT,        -- 'Equity' | 'Fixed Income' | 'ETF'
    domicile            TEXT,
    currency            TEXT,
    
    -- The transformation data
    field_mapping       JSONB       NOT NULL,
    transformed_record  JSONB       NOT NULL,
    
    -- Quality signals
    confidence_score    FLOAT       NOT NULL DEFAULT 1.0,
    was_human_approved  BOOLEAN     NOT NULL DEFAULT FALSE,
    
    -- Versioning / soft-delete
    is_active           BOOLEAN     NOT NULL DEFAULT TRUE,
    superseded_by       UUID        REFERENCES transformation_examples(id),
    version             INT         NOT NULL DEFAULT 1,
    
    -- Audit
    source_file         TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### The `content_hash` Column: Duplicate Detection

This is a **SHA-256 hash** that prevents duplicate examples from being stored:

```python
# From rag/store.py
source_text  = serialize_record(source_record, field_mapping)
hash_input   = source_text + json.dumps(metadata, sort_keys=True)
content_hash = hashlib.sha256(hash_input.encode()).hexdigest()
```

**What it hashes:**
- The serialized source record (field names + values)
- The metadata (client_id, source_format, asset_class, domicile, currency) — sorted for consistency

**Why it matters:**
1. **Idempotency**: If the same document is processed twice, the hash is identical
2. **Version management**: The hash identifies equivalent transformations across versions
3. **Quick lookup**: Find existing records without comparing large JSON blobs

**Example:**
```
Record A:
  source_text: "fund_name: Growth Fund | nav: 1234.50"
  metadata: {"client_id": "ACME", "source_format": "CSV", ...}
  content_hash: "a3b2c1d4e5f6g7h8i9j0..." (SHA-256)

Record B (same source, different transformation result):
  source_text: "fund_name: Growth Fund | nav: 1234.50"
  metadata: {"client_id": "ACME", "source_format": "CSV", ...}
  content_hash: "a3b2c1d4e5f6g7h8i9j0..." (SAME HASH!)
  
Result: Triggers the "should_replace" logic instead of creating a duplicate
```

### Versioning & Soft-Delete Pattern

The schema supports an audit trail:

```sql
is_active           BOOLEAN     DEFAULT TRUE,
superseded_by       UUID        REFERENCES transformation_examples(id),
version             INT         DEFAULT 1,
```

**Scenario: Better transformation arrives**

1. **Old record (v1):** Auto-approved with score 0.75
2. **New record (v2):** Human-approved (higher quality)
3. **Action:**
   - Old record: `is_active = FALSE, superseded_by = <new_id>, version = 1`
   - New record: `is_active = TRUE, version = 2`
4. **Retrieval**: Only `is_active = TRUE` rows participate in RAG

This preserves the full history for auditing while keeping only the best version active.

---

## Indexing Strategy

The schema uses a **hybrid indexing approach**:

### 1. Vector Index (Approximate Nearest Neighbors)
```sql
CREATE INDEX idx_embedding_active
    ON transformation_examples
    USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100)
    WHERE is_active = TRUE;
```

- **Type**: IVFFlat (Inverted File Flat) — fast approximate similarity search
- **Operator**: `vector_cosine_ops` — cosine distance for semantic similarity
- **Filters on**: `WHERE is_active = TRUE` — only searches active examples
- **Lists**: 100 — trade-off between speed and accuracy

### 2. Metadata B-Tree Indexes (Fast Pre-Filtering)
```sql
CREATE INDEX idx_client_id
    ON transformation_examples (client_id) WHERE is_active = TRUE;
CREATE INDEX idx_source_format
    ON transformation_examples (source_format) WHERE is_active = TRUE;
CREATE INDEX idx_asset_class
    ON transformation_examples (asset_class) WHERE is_active = TRUE;
CREATE INDEX idx_content_hash
    ON transformation_examples (content_hash);
CREATE INDEX idx_human_approved
    ON transformation_examples (was_human_approved) WHERE is_active = TRUE;
```

**Why this design matters:**

The retriever uses a **5-level fallback strategy**, and these indexes enable efficient pre-filtering:

1. **Level 1**: `WHERE client_id = ? AND source_format = ? AND asset_class = ?` → uses 3 indexes
2. **Level 2**: `WHERE client_id = ? AND asset_class = ?` → uses 2 indexes
3. **Level 3**: `WHERE asset_class = ? AND domicile = ?` → uses index on asset_class
4. **Level 4**: `WHERE asset_class = ?` → uses single index
5. **Level 5**: Full vector search across all records → uses vector index

Then within the filtered set, **vector similarity** finds the N closest matches.

### 3. Hash Index (Duplicate Prevention)
```sql
CREATE INDEX idx_content_hash
    ON transformation_examples (content_hash);
```

**Non-selective** (no `WHERE is_active = TRUE`) because:
- Needs to check ALL versions (active and superseded)
- The `_find_active()` method specifically filters by hash + `is_active = TRUE`

---

## Supporting Tables

### `transform_jobs` (Async Job Tracking)
```sql
CREATE TABLE transform_jobs (
    id           TEXT        PRIMARY KEY,
    status       TEXT        NOT NULL DEFAULT 'pending',
                             -- 'pending' | 'processing' | 'completed' | 'failed'
    source_file  TEXT,
    metadata     JSONB,
    result       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);
```

Tracks long-running transformation jobs. The API returns a job ID immediately (`202 Accepted`) and the client polls this table for status.

### `quarantine_queue` (Failed/Uncertain Transformations)
```sql
CREATE TABLE quarantine_queue (
    id               UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    source_file      TEXT,
    -- ... (additional columns in full schema)
);
```

Records that fail validation or have low retrieval confidence are held here for manual review and correction.

---

## Content Hash in Action: Example Flow

```
INPUT: New CSV from client "ACME", containing:
  Fund Name: "Tech Growth"
  NAV: "5000.00"

STEP 1: Serialize source
  source_text = "fund_name: Tech Growth | nav: 5000.00"

STEP 2: Combine with metadata
  hash_input = "fund_name: Tech Growth | nav: 5000.00" + 
               '{"asset_class": "Equity", "client_id": "ACME", ...}'

STEP 3: Hash it
  content_hash = SHA256(hash_input) 
               = "7a8b9c0d1e2f3g4h5i6j7k8l9m0n1o2p"

STEP 4: Look up existing
  SELECT * FROM transformation_examples 
  WHERE content_hash = '7a8b9c0d...' AND is_active = TRUE

RESULT:
  - Found? → Use versioning logic (replace if better)
  - Not found? → Insert as new example (v1)
```

This ensures the RAG knowledge base never stores duplicate patterns, maintaining efficiency and preventing training examples from conflicting with each other.

## @volsae99

have i missed anything else that is worth mentioning about RAG architecture which will help to understand it

## Copilot

Yes! Here are the critical architectural details you should understand:

## 1. **The Two-Phase Retrieval System**

The retriever uses a **clever hybrid approach** that combines SQL filtering with vector search:

```python
# Phase 1: SQL WHERE clause narrows candidate pool by metadata
# Phase 2: pgvector cosine distance ranks within that pool
```

**Why this matters:** 
- Pure vector search across millions of rows is expensive
- Metadata pre-filtering reduces the search space dramatically
- Example: Instead of searching 1M rows, narrow to 50K (same client) then rank those 50K by vector similarity

---

## 2. **Graceful Metadata Degradation & Fallback Levels**

This is the **most elegant part** of the architecture. When metadata is incomplete, the system automatically degrades gracefully:

```python
FALLBACK_LEVELS = [
    {"level": 1, "name": "full match",
     "confidence": "high",
     "filters": ["client_id", "source_format", "asset_class"]},
    {"level": 2, "name": "client + format",
     "confidence": "good",
     "filters": ["client_id", "source_format"]},
    {"level": 3, "name": "client only",
     "confidence": "medium",
     "filters": ["client_id"]},
    {"level": 4, "name": "format + asset class (cross-client)",
     "confidence": "low",
     "filters": ["source_format", "asset_class"]},
    {"level": 5, "name": "pure vector — no metadata",
     "confidence": "cold_start",
     "filters": []},
]
```

**Real-world scenarios:**

| Scenario | What Happens |
|----------|--------------|
| **Vanguard, CSV, Equity** | Level 1 hit → highest confidence |
| **Vanguard, CSV, unknown asset class** | Skips L1, tries L2 (client + format) → "good" confidence |
| **New client, CSV, Equity** | Skips L1-L3 (no client), uses L4 (format + asset cross-client) → "low" confidence |
| **Brand new everything** | Falls through all levels, uses L5 pure vector → "cold_start" |

**Key insight:** The system **always** returns a result—it never fails. It just marks low-confidence retrievals so Claude can be more cautious.

---

## 3. **Confidence-Aware Prompt Instructions**

The confidence label drives how restrictive Claude's instructions are:

```python
CONFIDENCE_INSTRUCTIONS = {
    "high":       "Trust the examples fully. Apply patterns without question.",
    "good":       "Examples are reliable. Apply inferred fields if consistent.",
    "medium":     "Moderate confidence. Null out ambiguous fields.",
    "low":        "Low confidence. ONLY fill fields explicitly in source.",
    "cold_start": "No relevant examples. Extremely conservative. Flag everything."
}
```

**Example prompt instruction for cold_start:**
```
If retrieval level == 5, flag ALL non-obvious field interpretations
```

This prevents hallucination when starting fresh with a brand-new client.

---

## 4. **The Critical `min_results` Parameter**

The retriever loops until it finds `min_results` examples:

```python
for spec in FALLBACK_LEVELS:
    results = self._query(...)
    if len(results) >= min_results:
        return RetrievalResult(...)
```

**Why it matters:**
- Default `min_results=1` means it will always find *something* (even if just pure vector)
- But the prompt adapts confidence based on retrieval level
- If you need higher quality, you could increase `min_results`, forcing the system to find more examples before returning

---

## 5. **Active-Only Retrieval**

All queries filter by `is_active = TRUE`:

```sql
SELECT * FROM transformation_examples
WHERE is_active = TRUE
  AND confidence_score >= 0.6
  AND <other metadata filters>
```

**Why this matters:**
- Superseded examples are never used for RAG
- Only the best version of each pattern is available
- Audit trail preserved in the database, but retrieval always uses current best

---

## 6. **The Similarity Score in Examples**

Each retrieved example includes a similarity metric:

```python
1 - (embedding <=> %s::vector) AS similarity
```

This is converted to a 0-1 score:
- **0.95+** = "very similar pattern"
- **0.80-0.94** = "related but not identical"
- **0.60-0.79** = "somewhat relevant"

**Used in prompt:**
```
--- Example 1 (similarity: 0.89, human-approved) ---
```

Claude sees the score and can weight examples accordingly. High similarity + human-approved = extremely reliable.

---

## 7. **Approved-Only Filtering**

```python
def retrieve(self, ..., approved_only: bool = True, ...):
    if approved_only:
        conditions.append("was_human_approved = TRUE")
```

**Two modes:**

1. **`approved_only=True`** (default in production)
   - Only uses human-verified transformations
   - Higher quality, smaller pool
   - Good for critical transformations

2. **`approved_only=False`** (development/exploration)
   - Includes auto-approved examples
   - Larger pool, faster feedback loop
   - For training new clients

---

## 8. **The Complete Flow Diagram**

```
Input Record
    ↓
Serialize + Embed → query_vector (1536-dim)
    ↓
FOR each fallback level (1-5):
    ├─ Extract applicable filters from metadata
    ├─ SQL: WHERE is_active=TRUE 
    │        AND confidence_score >= 0.6
    │        AND <filters>
    ├─ Vector: ORDER BY embedding <=> query_vector
    ├─ Return top_k results with similarity scores
    └─ If >= min_results: STOP and return RetrievalResult
    
IF all levels exhausted:
    └─ Return empty list with level=5, confidence="cold_start"
    
RetrievalResult struct:
  examples[]         ← actual examples with similarity scores
  level              ← which fallback succeeded (1-5)
  confidence_label   ← "high" | "good" | "medium" | "low" | "cold_start"
  filters_applied    ← which metadata was used
  
Claude sees this and:
  ├─ High/good: Apply patterns silently
  ├─ Medium: Conservative, null ambiguous fields
  ├─ Low: Only fill what's explicit
  └─ Cold_start: Flag everything
```

---

## 9. **Why This Architecture Scales**

| Component | Scales How |
|-----------|-----------|
| **Metadata filtering** | B-Tree indexes are O(log n) |
| **Vector search** | IVFFlat ANN reduces from O(n) to O(sqrt n) |
| **Soft-delete versioning** | Only `is_active=TRUE` searched, old versions ignored |
| **Graceful degradation** | If metadata missing, system doesn't break—just drops confidence |

---

## 10. **The Missing Piece: How It Closes the Loop**

When a quarantine record is **manually corrected and approved**, it:

1. Gets stored as a new transformation example with `was_human_approved=TRUE`
2. Gets a high `confidence_score` (usually 1.0)
3. Might **replace** an older auto-approved version via content hash matching
4. Becomes immediately available for future RAG retrievals

**Example:**
```
Day 1: Auto-approved v1 (score 0.75, has errors)
       ↓
Day 2: Human corrects → new v2 (score 1.0, was_human_approved=TRUE)
       ↓
Day 3: New similar record → L1 retrieval finds v2, not v1
```

This creates a **self-improving system** where corrections automatically improve future transformations.

---

## Summary: What Makes This RAG Design Special

1. **Always returns a result** (graceful degradation via fallback levels)
2. **Confident retrievals are trustworthy** (marked by human approval + vector similarity)
3. **Low-confidence retrievals trigger caution** (different prompt instructions)
4. **Hybrid search** (metadata + vectors) beats pure vector or pure keyword search
5. **Soft-delete versioning** (audit trail + always use best version)
6. **Self-improving** (corrections become training examples automatically)

This is a **production-grade RAG system** designed for real-world variability where metadata is incomplete and new clients arrive constantly.
