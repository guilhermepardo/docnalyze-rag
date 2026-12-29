-- Applied every time the service starts, so every statement must be safe to repeat.
CREATE EXTENSION IF NOT EXISTS vector;

-- The passages of each file's text, with their vectors. Files, their owners and who may read them live in
-- docnalyze-api: every search must be limited to the file IDs it allows.
CREATE TABLE IF NOT EXISTS chunks (
    file_id uuid NOT NULL,
    -- Order in the file, starting at 0.
    position integer NOT NULL,
    start_page integer NOT NULL,
    end_page integer NOT NULL,
    text text NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (file_id, position)
);

-- A file is uploaded once and never replaced, so it has no versions.
ALTER TABLE chunks DROP COLUMN IF EXISTS version;

-- The headings the passage is under, such as "Contract > Payment > Fines". Empty before the first heading.
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS headings text NOT NULL DEFAULT '';

-- For searching exact words, such as names and clause numbers. 'simple' has no rules of any language, so it works for
-- all that put spaces between words. Chinese, Japanese and Thai do not: those rely on the vectors.
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS words tsvector NOT NULL
    GENERATED ALWAYS AS (to_tsvector('simple', headings || ' ' || text)) STORED;
CREATE INDEX IF NOT EXISTS chunks_words ON chunks USING gin (words);
