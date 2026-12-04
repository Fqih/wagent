-- Stage 1b: schedule, reminders, money, and confirmations for destructive actions.
CREATE TABLE events (
  id bigserial PRIMARY KEY,
  jid text NOT NULL,
  title text NOT NULL,
  start_at timestamptz NOT NULL,
  notes text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_jid_start ON events (jid, start_at);

-- sending = claimed by the worker; a crash or timeout while sending ends in 'ambiguous',
-- which is never retried automatically (better a missed reminder than a duplicate).
CREATE TABLE reminders (
  id bigserial PRIMARY KEY,
  jid text NOT NULL,
  event_id bigint REFERENCES events ON DELETE SET NULL,
  text text NOT NULL,
  due_at timestamptz NOT NULL,
  repeat text CHECK (repeat IN ('daily', 'weekly', 'monthly')),
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'ambiguous', 'cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  sent_at timestamptz,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reminders_due ON reminders (due_at) WHERE status = 'pending';

CREATE TABLE transactions (
  id bigserial PRIMARY KEY,
  jid text NOT NULL,
  type text NOT NULL CHECK (type IN ('in', 'out')),
  amount_idr bigint NOT NULL CHECK (amount_idr > 0),
  category text NOT NULL,
  note text NOT NULL DEFAULT '',
  occurred_at timestamptz NOT NULL DEFAULT now(),
  source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'ocr')),
  file_id bigint REFERENCES files ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX transactions_jid_occurred ON transactions (jid, occurred_at);

-- Monthly limit per category.
CREATE TABLE budgets (
  jid text NOT NULL,
  category text NOT NULL,
  limit_idr bigint NOT NULL CHECK (limit_idr > 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (jid, category)
);

CREATE TABLE pending_actions (
  id bigserial PRIMARY KEY,
  jid text NOT NULL,
  tool text NOT NULL,
  payload jsonb NOT NULL,
  summary text NOT NULL,
  confirm_wa_msg_id text,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'cancelled', 'expired')),
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX pending_actions_open ON pending_actions (jid) WHERE status = 'pending';

-- Files: owner-given alias and tags (spec), searchable.
ALTER TABLE files DROP COLUMN tsv;
ALTER TABLE files ADD COLUMN alias text NOT NULL DEFAULT '', ADD COLUMN tags text[] NOT NULL DEFAULT '{}';
ALTER TABLE files ADD COLUMN tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple',
  alias || ' ' || filename || ' ' || caption || ' ' || coalesce(doc_period, '') || ' ' || content)) STORED;
CREATE INDEX files_tsv ON files USING gin (tsv);
