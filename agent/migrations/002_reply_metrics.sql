-- How long a reply took (inbound stored -> reply sent) and why it failed, for the dashboard.
ALTER TABLE messages ADD COLUMN latency_ms integer, ADD COLUMN error text;
