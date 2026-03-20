-- Smart Routing — full schema migration
-- Run once against your Postgres database before starting the API.

-- ── Extensions ────────────────────────────────────────────────────────────
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "pgcrypto";   -- for gen_random_uuid()

-- ── RAG knowledge base ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS transformation_examples (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),

    -- The serialised text that was embedded
    source_text         TEXT        NOT NULL,

    -- 1536-dim embedding from text-embedding-3-small
    embedding           VECTOR(1536) NOT NULL,

    -- SHA-256(source_text + metadata) — used for duplicate detection
    content_hash        TEXT        NOT NULL,

    -- Metadata columns for pre-filtering (indexed individually)
    client_id           TEXT,
    source_format       TEXT,        -- 'csv' | 'excel' | 'pdf'
    asset_class         TEXT,        -- 'Equity' | 'Fixed Income' | 'ETF' …
    domicile            TEXT,
    currency            TEXT,

    -- The field mapping and output that this example represents
    field_mapping       JSONB       NOT NULL,
    transformed_record  JSONB       NOT NULL,

    -- Quality signals
    confidence_score    FLOAT       NOT NULL DEFAULT 1.0,
    was_human_approved  BOOLEAN     NOT NULL DEFAULT FALSE,

    -- Soft-delete / versioning
    is_active           BOOLEAN     NOT NULL DEFAULT TRUE,
    superseded_by       UUID        REFERENCES transformation_examples(id),
    version             INT         NOT NULL DEFAULT 1,

    -- Audit
    source_file         TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ANN index on active rows only
CREATE INDEX IF NOT EXISTS idx_embedding_active
    ON transformation_examples
    USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100)
    WHERE is_active = TRUE;

-- Metadata B-tree indexes for fast pre-filtering
CREATE INDEX IF NOT EXISTS idx_client_id
    ON transformation_examples (client_id) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_source_format
    ON transformation_examples (source_format) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_asset_class
    ON transformation_examples (asset_class) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_content_hash
    ON transformation_examples (content_hash);
CREATE INDEX IF NOT EXISTS idx_human_approved
    ON transformation_examples (was_human_approved) WHERE is_active = TRUE;

-- ── Async job tracking ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS transform_jobs (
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

CREATE INDEX IF NOT EXISTS idx_jobs_status
    ON transform_jobs (status);
CREATE INDEX IF NOT EXISTS idx_jobs_created
    ON transform_jobs (created_at DESC);

-- ── Quarantine queue ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS quarantine_queue (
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

CREATE INDEX IF NOT EXISTS idx_quarantine_pending
    ON quarantine_queue (reviewed, created_at DESC);
