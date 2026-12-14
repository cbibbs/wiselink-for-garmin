-- WiseLink for Garmin: database setup (ADR-0002).
-- Run once in the Supabase SQL editor as the project owner (postgres).
-- Then set a strong password for the role (see README step "Database"):
--   ALTER ROLE wiselink_sync WITH PASSWORD '<generate a long random password>';
-- Do NOT add the "wiselink" schema to the Data API's exposed schemas.

begin;

create schema if not exists wiselink;
revoke all on schema wiselink from public;

-- Encrypted token bundles (AES-256-GCM, see ADR-0003). No plaintext ever.
create table if not exists wiselink.secret (
  name         text primary key check (name in ('wyze', 'garmin')),
  nonce        bytea not null check (octet_length(nonce) = 12),
  ciphertext   bytea not null,
  key_version  integer not null default 1,
  updated_at   timestamptz not null default now()
);

-- Dedupe ledger (SPEC section 5). Stores the minimum: no body composition.
create table if not exists wiselink.ledger (
  key           text primary key,
  measured_at   timestamptz not null unique,
  weight_kg     numeric(6, 2) not null,
  status        text not null check (status in ('pending', 'synced', 'rejected')),
  reason        text,
  attempts      integer not null default 0,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

-- Run history for `wiselink status` (no sensitive data).
create table if not exists wiselink.run (
  id            bigint generated always as identity primary key,
  started_at    timestamptz not null default now(),
  finished_at   timestamptz,
  outcome       text check (outcome in ('ok', 'failed', 'skipped')),
  category      text,
  fetched       integer not null default 0,
  uploaded      integer not null default 0,
  reconciled    integer not null default 0,
  rejected      integer not null default 0
);

-- Single-row lease so overlapping runs never process the same records.
create table if not exists wiselink.run_lease (
  id          boolean primary key default true check (id),
  holder      text,
  expires_at  timestamptz not null default 'epoch'
);
insert into wiselink.run_lease (id) values (true) on conflict do nothing;

-- RLS on, no policies: anon/authenticated see nothing even if the schema is
-- ever exposed. wiselink_sync gets access only through the policies below.
alter table wiselink.secret    enable row level security;
alter table wiselink.ledger    enable row level security;
alter table wiselink.run       enable row level security;
alter table wiselink.run_lease enable row level security;

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'wiselink_sync') then
    create role wiselink_sync login noinherit nocreatedb nocreaterole nobypassrls;
  end if;
end $$;

revoke all on all tables in schema wiselink from public, anon, authenticated;
grant usage on schema wiselink to wiselink_sync;
grant select, insert, update on wiselink.secret, wiselink.ledger, wiselink.run, wiselink.run_lease to wiselink_sync;
grant usage on all sequences in schema wiselink to wiselink_sync;

drop policy if exists wiselink_sync_all on wiselink.secret;
drop policy if exists wiselink_sync_all on wiselink.ledger;
drop policy if exists wiselink_sync_all on wiselink.run;
drop policy if exists wiselink_sync_all on wiselink.run_lease;
create policy wiselink_sync_all on wiselink.secret    for all to wiselink_sync using (true) with check (true);
create policy wiselink_sync_all on wiselink.ledger    for all to wiselink_sync using (true) with check (true);
create policy wiselink_sync_all on wiselink.run       for all to wiselink_sync using (true) with check (true);
create policy wiselink_sync_all on wiselink.run_lease for all to wiselink_sync using (true) with check (true);

-- The role needs nothing in other schemas.
revoke all on schema public from wiselink_sync;

commit;
