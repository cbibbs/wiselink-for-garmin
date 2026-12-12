-- WiseLink for Garmin: Health Connect phone relay (ADR-0008).
-- Run once after 001_schema.sql, as the project owner, in the SQL editor.

begin;

-- Weigh-ins posted by the phone relay. Not exposed through the Data API.
create table if not exists wiselink.inbox (
  source_id            text primary key check (char_length(source_id) between 1 and 128),
  measured_at          timestamptz not null,
  zone_offset_seconds  integer check (zone_offset_seconds between -64800 and 64800),
  weight_kg            numeric(6, 2) not null check (weight_kg > 0 and weight_kg < 700),
  body_fat_pct         numeric(5, 2) check (body_fat_pct >= 0 and body_fat_pct <= 100),
  body_water_kg        numeric(6, 2) check (body_water_kg >= 0 and body_water_kg < 700),
  bone_kg              numeric(5, 2) check (bone_kg >= 0 and bone_kg < 100),
  lean_kg              numeric(6, 2) check (lean_kg >= 0 and lean_kg < 700),
  bmr_kcal_day         numeric(6, 1) check (bmr_kcal_day >= 0 and bmr_kcal_day < 20000),
  origin               text not null check (char_length(origin) between 1 and 200),
  received_at          timestamptz not null default now()
);
create index if not exists inbox_measured_at on wiselink.inbox (measured_at);

-- Single relay token (hash only) plus the phone's last heartbeat.
create table if not exists wiselink.relay_token (
  id            boolean primary key default true check (id),
  token_sha256  text not null check (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at    timestamptz not null default now(),
  last_seen_at  timestamptz,
  last_count    integer
);

alter table wiselink.inbox       enable row level security;
alter table wiselink.relay_token enable row level security;
revoke all on wiselink.inbox, wiselink.relay_token from public, anon, authenticated;

-- The sync job reads the inbox, prunes old rows, and manages the token hash.
grant select, delete on wiselink.inbox to wiselink_sync;
grant select, insert, update on wiselink.relay_token to wiselink_sync;
drop policy if exists wiselink_sync_all on wiselink.inbox;
drop policy if exists wiselink_sync_all on wiselink.relay_token;
create policy wiselink_sync_all on wiselink.inbox       for all to wiselink_sync using (true) with check (true);
create policy wiselink_sync_all on wiselink.relay_token for all to wiselink_sync using (true) with check (true);

-- The Edge Function runs its statements as this NOLOGIN role.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'wiselink_ingest') then
    create role wiselink_ingest nologin noinherit nocreatedb nocreaterole nobypassrls;
  end if;
end $$;
-- Let the function's connection user switch to it (SET LOCAL ROLE).
grant wiselink_ingest to postgres;

grant usage on schema wiselink to wiselink_ingest;
grant insert on wiselink.inbox to wiselink_ingest;
-- ON CONFLICT (source_id) needs to read the key column only, not health values.
grant select (source_id) on wiselink.inbox to wiselink_ingest;
grant select, update (last_seen_at, last_count) on wiselink.relay_token to wiselink_ingest;
drop policy if exists wiselink_ingest_insert on wiselink.inbox;
drop policy if exists wiselink_ingest_token on wiselink.relay_token;
create policy wiselink_ingest_insert on wiselink.inbox for insert to wiselink_ingest with check (true);
drop policy if exists wiselink_ingest_select on wiselink.inbox;
create policy wiselink_ingest_select on wiselink.inbox for select to wiselink_ingest using (true);
create policy wiselink_ingest_token on wiselink.relay_token for all to wiselink_ingest using (true) with check (true);

commit;
