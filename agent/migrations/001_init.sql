-- Stage 0: inbound/outbound log (dedup by WhatsApp message id) and runtime settings.
CREATE TABLE messages (
    id          bigserial PRIMARY KEY,
    wa_msg_id   text UNIQUE NOT NULL,
    jid         text NOT NULL,
    role        text NOT NULL CHECK (role IN ('user', 'assistant')),
    content     text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_jid_created ON messages (jid, created_at DESC);

CREATE TABLE settings (
    key         text PRIMARY KEY,
    value       jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
