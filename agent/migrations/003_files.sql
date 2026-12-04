-- Files received on WhatsApp. Sensitive files are encrypted on disk and their content is never
-- extracted, so it cannot reach the LLM or the search index.
CREATE TABLE files (
  id bigserial PRIMARY KEY,
  wa_msg_id text UNIQUE,
  jid text NOT NULL,
  path text NOT NULL,
  filename text NOT NULL,
  mime text NOT NULL,
  size integer NOT NULL,
  caption text NOT NULL DEFAULT '',
  doc_period text CHECK (doc_period ~ '^\d{4}-\d{2}$'),
  sensitive boolean NOT NULL DEFAULT false,
  content text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  tsv tsvector GENERATED ALWAYS AS (
    to_tsvector('simple', filename || ' ' || caption || ' ' || coalesce(doc_period, '') || ' ' || content)) STORED
);
CREATE INDEX files_tsv ON files USING gin (tsv);
CREATE INDEX files_jid_created ON files (jid, created_at DESC);
