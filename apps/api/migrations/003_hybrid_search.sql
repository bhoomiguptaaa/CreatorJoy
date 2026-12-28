-- Hybrid Search (Dense pgvector HNSW + Lexical tsvector GIN + RRF)
-- Run with: psql "$DATABASE_URL" -f migrations/003_hybrid_search.sql
--
-- Uses an expression GIN index so hybrid queries work immediately even before
-- migration and accelerate automatically once this index is created.

CREATE INDEX IF NOT EXISTS idx_chunks_text_tsv_gin
    ON chunks USING gin (to_tsvector('english', text));
