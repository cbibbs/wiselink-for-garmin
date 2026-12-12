# ADR-0002: State in Supabase Postgres through a dedicated least-privilege role

Status: Accepted (2026-12-12)

## Context
Runners are ephemeral; rotated tokens and the dedupe ledger must persist.
The brief recommends Supabase and mentions RLS or service-role access.

## Decision
- Use Supabase Postgres, connecting with `psycopg` directly to the **session
  pooler** (IPv4; GitHub runners have no IPv6, and Supabase's direct host is
  IPv6-only on the free plan).
- Create a schema `wiselink` and a login role `wiselink_sync` that owns
  nothing and has only `USAGE` on that schema plus `SELECT, INSERT, UPDATE` on
  its three tables. No `DELETE`, no DDL, no access to `public`, `auth`, or
  `storage`.
- Do **not** use the `service_role` key. It bypasses RLS for the whole
  project, and Supabase projects often host other apps.
- Do **not** expose the `wiselink` schema in the Data API. RLS is still
  enabled on every table with no policies, so even if someone later exposes the
  schema, `anon` and `authenticated` see nothing.
- A run lease row (`wiselink.run_lease`) instead of `pg_advisory_lock`, because
  advisory locks are session-scoped and break under transaction-mode pooling.

## Consequences
- One extra setup step (run `sql/001_schema.sql` in the Supabase SQL editor,
  then set the role password). Documented in the README.
- Hourly queries keep the free project from pausing (pauses after 7 idle days).
- Alternatives considered: GitHub Actions secrets as token store (needs a PAT
  with secrets write: larger blast radius) and Actions cache/artifacts (not
  durable, readable by any workflow in the repo). Rejected.
