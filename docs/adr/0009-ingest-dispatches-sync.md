# ADR-0009: The ingest function starts the sync workflow

Status: Accepted (2026-12-14). Refines ADR-0001; GitHub's schedule stays as
the backstop.

## Context

ADR-0001 runs the sync on a GitHub Actions `schedule` (hourly at :17).
GitHub documents scheduled runs as best effort. In practice, on Dec 12 to 14,
2026 this repository got 4 scheduled runs in about 44 hours, so a weigh-in
could wait many hours for Garmin, against the brief's "within about an hour"
(accepted risk AR-3 covered small delays, not this).

Since ADR-0008 every weigh-in already passes through the `wiselink-ingest`
Edge Function, and the relay app calls it about hourly even with no new data.

## Decision

After a successful ingest the function calls GitHub's
`POST /repos/{owner}/{repo}/actions/workflows/sync.yml/dispatches` (ref
`main`) when:

- the request inserted at least one new weigh-in and the last dispatch was 2
  or more minutes ago, or
- 55 or more minutes have passed since the last dispatch (hourly fallback on
  heartbeats).

`wiselink.relay_token.last_dispatch_at` (migration 003) records successful
dispatches; `wiselink_ingest` may read and update only that column in
addition to its earlier grants. The call has a 5 s timeout, never fails the
ingest, and logs only the HTTP status.

Credentials: a fine-grained personal access token limited to this one
repository with **Actions: read and write** only, stored as the Supabase Edge
Function secret `GITHUB_DISPATCH_TOKEN` with `GITHUB_REPOSITORY`. Without them
the function behaves as before.

## Consequences

- New weigh-ins reach Garmin minutes after the relay sends them.
- The sync still runs only from `main` in the `production` environment, so
  the token cannot make a sync run other code or reach its secrets. With
  Actions write it can also cancel, re-run or delete workflow runs of this
  repository; that is the accepted blast radius if Supabase is compromised.
- The token expires; when it does, dispatches fail (logged as `dispatch
  status=401`) and syncing falls back to the schedule until it is replaced.
- Overlapping dispatches are harmless: the workflow's concurrency group and
  the run lease serialize them.
