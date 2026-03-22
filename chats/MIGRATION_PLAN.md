# Migration plan: abstracting Smart Routing RAG into a reusable framework

## 1. Title and purpose

This document describes how the Smart Routing document-processing service can evolve from an application-specific retrieval-augmented generation (RAG) stack into a **domain-agnostic, reusable framework** that other products can adopt without copying ad hoc modules. The goal is to preserve the behaviors that work well today—Postgres with pgvector, a metadata-first cascade retriever, weighted auto-validation with dynamic thresholds, and a human-in-the-loop quarantine path—while making boundaries explicit so embedding models, fallback policies, and orchestration can be swapped or extended without scattering changes across the codebase.

The scope of this plan is **architectural and migrational**: it summarizes the current implementation, lists gaps relative to a portable framework, proposes package boundaries and infrastructure expectations, and walks through the **data ingestion pipeline** from files to stored vectors. Later sections (retrieval details beyond ingestion, agentic and HITL behavior, phased rollout, and operational risks) can extend this document in follow-on work.

---

## 2. Current state summary

The following is anchored in this repository as it exists today.

- **Vector schema:** The table `transformation_examples` stores serialized source text, a fixed-dimension embedding (`VECTOR(1536)` aligned with the current OpenAI embedding model), a content hash for deduplication, indexed metadata columns for pre-filtering (`client_id`, `source_format`, `asset_class`, and related fields), JSON payloads for mappings and outputs, quality fields (`confidence_score`, `was_human_approved`), and lifecycle fields (`is_active`, `superseded_by`, `version`) plus audit timestamps. The defining migration is `migrations/001_initial_schema.sql`.

- **Embeddings:** OpenAI `text-embedding-3-small` is used via `rag/embedder.py` (`embed`, `serialize_record`). Model name and dimension are centralized in `config.py` as `EMBED_MODEL`, `EMBED_DIM`, and `TOP_K`.

- **Store and ingest:** `RAGStore.store_example` in `rag/store.py` hashes `source_text` together with sorted metadata, embeds, and inserts or replaces rows according to supersession rules (for example, human-approved examples can replace lower-trust rows). `RAGStore.get_record_history(content_hash)` returns **audit and version chains** for a stored example—not conversational context.

- **Retrieval:** Retrieval is implemented by **`RAGRetriever` in `rag/retriever.py`**, not by LangChain. It runs SQL pre-filters on metadata, ranks by cosine distance in pgvector (`ORDER BY embedding <=> query`), and walks through **five ordered fallback levels** (`FALLBACK_LEVELS`) until enough results are returned. Query construction uses the **current row** embedding from `embed(serialize_record(source_record))` plus job/file **metadata** (for example `client_id`, `source_format`, `asset_class`). There is **no** multi-turn chat state and **no** “history-aware” rewrite of the user query in the retriever sense.

- **Generation:** The RAG path calls Anthropic’s Messages API through `agent/transformer_rag.py`, with prompts assembled in `rag/prompt_builder.py` (including confidence labels that depend on retrieval level).

- **Orchestration:** The end-to-end job is a **sequential pipeline** in `api/background.py` (`run_transform_job`), executed off the async event loop with `asyncio.to_thread`. Stages are ingest → schema detection (and optional client inference) → per-row transform with retrieval, validation, and branching to vector store seeding or quarantine. There is **no** LangChain or LangGraph dependency in `requirements.txt`.

- **Human versus automatic paths:** `agent/validator_auto.py` combines a weighted score with retrieval level; `agent/threshold_policy.py` adjusts the approval bar; failed checks go to `agent/quarantine.py`. High-scoring automatic rows can seed the store; quarantine resolution in `api/routes/quarantine.py` can call `store_example` with full human trust.

---

## 3. Gap analysis

- **No LangChain:** The project does not list `langchain` (or related packages) in `requirements.txt`. Retrieval, prompting, and orchestration are custom. Any future LangChain or LangGraph integration would be an **optional adapter** layered on top of the same contracts, not a rename of the current stack.

- **No “HistoryAwareRetriever” as chat history:** Naming matters for reuse. The live retriever is best described as a **metadata-aware cascade retriever**: it degrades metadata filters across levels and ranks by vector similarity. The only “history” API today is **`get_record_history`** for **versioning and audit** of stored examples. A reusable framework should use that name or **“metadata-aware cascade retriever”** and should not imply conversational turn history unless that feature is explicitly added later.

- **No Markdown document loader:** Ingestion supports CSV, Excel (largest sheet), and PDF table extraction via `agent/ingestion.py`. A Markdown or plain-text table loader is not present; adding one would be a pluggable loader concern under a future `DocumentLoader` / `TableLoader` abstraction.

- **Quarantine versus background metadata parity:** The background job path passes rich normalized metadata into `store_example` (see `api/background.py`). Quarantine resolution paths should stay aligned so human-approved examples do not silently store slimmer metadata than the automatic path, unless that is an intentional product decision.

- **Embedding dimension coupling:** The database column is fixed at `VECTOR(1536)` in the migration while Python uses `EMBED_DIM`. Swapping embedding models requires coordinated migration and a single source of truth for dimension and model name to avoid drift.

---

## 4. Target architecture

The following package-style boundaries describe a portable layout without requiring an immediate physical move of files; they guide extraction and public APIs.

| Concern | Role | Illustrative contents |
|--------|------|------------------------|
| **`vector_store`** | Persistence, hashing, supersession, versioning | Today: `rag/store.py`, table shape in `migrations/001_initial_schema.sql` |
| **`fallback_retriever`** | Metadata-first SQL filters + vector rank + ordered levels | Today: `RAGRetriever`, `FALLBACK_LEVELS` in `rag/retriever.py` |
| **`embeddings`** | Serialize record → vector | Today: `rag/embedder.py`, shared `serialize_record` |
| **`orchestration`** | Job-level sequencing | Today: `run_transform_job` in `api/background.py`; could export `process_job(job_spec)` for library use with FastAPI as a thin HTTP shell |
| **`confidence`** | Scoring, thresholds, policy context | Today: `agent/validator_auto.py`, `agent/confidence.py`, `agent/threshold_policy.py` |
| **`hitl`** | Quarantine, escalation signals, learning loop from human resolution | Today: `agent/quarantine.py`, `api/routes/quarantine.py`, flags from `agent/transformer_rag.py` |

Optional future pieces: a **LangChain `VectorStore` or custom `Runnable`** that reimplements the same five-level cascade (parity with default LangChain retrievers is not automatic), and explicit types such as **`FallbackRetrieverConfig`** and **`ConfidenceGate`** as stable interfaces.

---

## 5. Infrastructure

- **Postgres with pgvector:** Use an image such as `pgvector/pgvector:pg16`, as in `docker-compose.yml`. Enable extensions `vector` and `pgcrypto` for UUIDs, matching `migrations/001_initial_schema.sql`.

- **Core RAG table (conceptual):** Document or example identity, serialized text, fixed-dimension embedding consistent with the chosen model, content hash for deduplication, first-class metadata columns for pre-filtering, JSON for flexible payloads, quality and lifecycle columns, and audit timestamps. Indexes should include an approximate nearest-neighbor index on embeddings (for example IVFFlat, with a partial predicate on active rows), B-tree (or composite) indexes on metadata used in `WHERE`, and an index on `content_hash`.

- **Docker:** Compose can run `postgres` with the migration file bind-mounted into `/docker-entrypoint-initdb.d/` so schema is applied on first boot. An `api` service can depend on `postgres`, set `POSTGRES_DSN` to the internal hostname, and mount a shared upload volume (for example `/tmp/smart_routing_uploads`).

- **Configuration:** Environment variables for `POSTGRES_DSN`, embedding and chat API keys (typically via `.env`). **Parameterize embedding model name and vector dimension in one place** (today `config.py` plus the SQL migration) so changing models does not require scattered edits.

- **Operational note:** IVFFlat list count and later HNSW options are tuning levers when data volume grows; `approved_only=True` on retrieval can yield an empty corpus if nothing is human-approved—an intentional trust filter to document for operators.

---

## 6. Data ingestion pipeline (from files to vector storage)

This section describes the **stages implemented today** from uploaded file to rows in `transformation_examples`, using full prose so implementers can map each step to code.

**Parse and normalize.** `FileIngester` in `agent/ingestion.py` accepts CSV, Excel, or PDF. CSV files become a list of row dictionaries with string cells; Excel uses the largest sheet by row count; PDFs use pdfplumber to extract tables per page and flatten them into rows. Each ingest returns **row records** plus **file-level metadata** (for example `format`, sheet name, column list, row counts).

**Merge job metadata.** In `run_transform_job` (`api/background.py`), the ingester’s metadata is merged with the caller-supplied `metadata` dictionary, and the file path is attached (as `filepath`) so downstream storage can record `source_file`.

**Schema understanding.** `SchemaDetector` in `agent/schema_detector.py` runs an LLM-driven field mapping over the sampled records. Optional `infer_client` logic can populate `client_id` in metadata when it was missing from the job but inferred from content.

**Per-row transformation and retrieval.** For each row, `RAGTransformer` (`agent/transformer_rag.py`) uses the detected mapping and merged metadata to retrieve similar examples via `RAGRetriever`, then calls the Anthropic API to produce a transformed record. Retrieval level and flags feed into later validation and optional human review.

**Validation and thresholding.** `AutoValidator` scores the result against the source row and retrieval level; `get_threshold` may raise or lower the bar from the base `AUTO_APPROVE_THRESHOLD` using business context (for example NAV, missing client, asset class rules).

**Automatic path to the vector store.** When validation **passes** and the composite **score is at least 0.90**, `rag_store.store_example` is called with the source row, field mapping, transformed record, and normalized metadata (client, format, asset class, domicile, currency, source file). Examples are embedded and upserted with deduplication and supersession semantics in `rag/store.py`.

**Quarantine and human promotion.** When validation does not pass, the row is enqueued to the quarantine queue with scores, flags, and `retrieval_level`. After human review, approved or corrected resolutions can call `store_example` with **confidence 1.0** and **human approval**, promoting those rows into the corpus with maximum trust.

**Framework-oriented reading.** For reuse, this pipeline decomposes naturally into a pluggable **document/table loader**, a **canonical record** type (row plus merged job metadata), and an **embedding pipeline** that mirrors `serialize_record` → `embed` → upsert with the same hashing and replace rules as `RAGStore`. Adding loaders (for example Markdown) would extend the first stage without changing store or retriever contracts.

---

*End of sections 1–6. Subsequent topics—retrieval algorithm details beyond ingestion boundaries, agentic and HITL layers, phased migration, and risk register—may be appended as sections 7+ when this plan is extended.*
