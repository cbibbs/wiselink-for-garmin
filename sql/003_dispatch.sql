-- WiseLink 003: the ingest function starts the sync workflow (ADR-0009).
-- Records when it last did, so new weigh-ins and the hourly fallback do not
-- dispatch more often than needed. Idempotent.
begin;

alter table wiselink.relay_token add column if not exists last_dispatch_at timestamptz;
grant select (last_dispatch_at), update (last_dispatch_at) on wiselink.relay_token to wiselink_ingest;

commit;
