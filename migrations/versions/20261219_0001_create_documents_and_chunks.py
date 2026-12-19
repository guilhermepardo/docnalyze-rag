"""Create the documents and chunks tables"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- One row per file of docnalyze-api. It is also the ingestion queue: the worker claims the pending ones.
        CREATE TABLE documents (
            file_id uuid PRIMARY KEY,
            -- The file's version in docnalyze-api, which changes when it is uploaded again.
            version bigint NOT NULL,
            -- The request to index it, chosen by docnalyze-api. Results of an earlier request are discarded.
            ingestion_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'processing', 'indexed', 'no_text', 'failed')),
            -- Goes up with every status change. The status is still to be reported while reported_sequence is lower.
            sequence integer NOT NULL DEFAULT 0,
            reported_sequence integer NOT NULL DEFAULT 0,
            attempts integer NOT NULL DEFAULT 0,
            run_after timestamptz NOT NULL DEFAULT now(),
            -- While processing: when the worker is taken for dead and the document can be claimed again.
            locked_until timestamptz,
            error text,
            pages_without_text integer[] NOT NULL DEFAULT '{}',
            -- Deleted files keep their row, so that a late request cannot bring them back.
            deleted_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (reported_sequence <= sequence),
            CHECK ((status = 'processing') = (locked_until IS NOT NULL))
        );

        CREATE INDEX documents_pending_index ON documents (run_after) WHERE status = 'pending';

        -- The passages of a document's text, with their vectors.
        CREATE TABLE chunks (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            file_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
            -- Order in the document, starting at 0.
            position integer NOT NULL CHECK (position >= 0),
            -- The titles of the sections it is in, outermost first.
            headings text[] NOT NULL DEFAULT '{}',
            start_page integer NOT NULL CHECK (start_page >= 1),
            end_page integer NOT NULL,
            text text NOT NULL,
            -- bge-m3 gives 1,024 numbers.
            embedding vector(1024) NOT NULL,
            -- Its index also finds a file's chunks.
            UNIQUE (file_id, position),
            CHECK (end_page >= start_page)
        );

        -- The app's user only reaches the chunks of the files listed in app.file_ids (allow_files() in app/db.py).
        -- Without a list, none. The inner SELECT makes Postgres read the list once per query, not once per row.
        ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
        CREATE POLICY chunks_of_allowed_files ON chunks TO docnalyze_rag_app
            USING (file_id = ANY (
                (SELECT string_to_array(current_setting('app.file_ids', true), ',')::uuid[])::uuid[]
            ));
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE chunks;
        DROP TABLE documents;
    """)
