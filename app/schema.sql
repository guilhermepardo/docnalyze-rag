-- Applied every time the service starts, so every statement must be safe to repeat.
CREATE EXTENSION IF NOT EXISTS vector;

-- The passages of each file's text, with their vectors. Files, their owners and who may read them live in
-- docnalyze-api: every search must be limited to the file IDs it allows.
CREATE TABLE IF NOT EXISTS chunks (
    file_id uuid NOT NULL,
    -- Order in the file, starting at 0.
    position integer NOT NULL,
    -- The file's version in docnalyze-api, which grows when it is uploaded again.
    version bigint NOT NULL,
    start_page integer NOT NULL,
    end_page integer NOT NULL,
    text text NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (file_id, position)
);
