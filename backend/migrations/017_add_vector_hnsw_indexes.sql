-- Migration 017: Replace IVFFlat vector indexes with HNSW
-- IVFFlat requires sufficient data per list (lists=100 needs ~1000+ rows).
-- HNSW works well for small-to-medium datasets typical of personal closets
-- and provides better recall without a minimum row requirement.

-- Drop old IVFFlat indexes if they exist
DROP INDEX IF EXISTS idx_closet_image_embedding;
DROP INDEX IF EXISTS idx_closet_text_embedding;

-- Create HNSW indexes for vector similarity search
-- m=16: max connections per layer (good balance of speed vs recall)
-- ef_construction=64: build-time search breadth (higher = better recall, slower build)
-- vector_ip_ops: inner product for normalized FashionCLIP embeddings
CREATE INDEX IF NOT EXISTS idx_closet_image_embedding
    ON closet_items
    USING hnsw (image_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_closet_text_embedding
    ON closet_items
    USING hnsw (text_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64);
