# Security

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting ("Report a vulnerability"
under the Security tab). Do not open a public issue for security problems.

## Design

The threat model is in [SPEC.md section 8](SPEC.md#8-threat-model). Summary:
account passwords are never stored; Wyze and Garmin tokens are encrypted with
AES-256-GCM before they reach the database; the database role can touch only
its own schema; workflow logs contain no secrets or health values; there are
no third-party GitHub Actions and all Python dependencies are hash-pinned.

## Audit log

Security audits are performed by Devin at two checkpoints (after the first
end-to-end sync, and before release). Each finding is either fixed or accepted
in writing by the maintainer and listed here.

| ID | Date | Finding | Resolution |
|----|------|---------|------------|
| AR-1 | 2026-12-12 | Depends on unofficial Wyze and Garmin APIs | Accepted by maintainer (Christopher), 2026-12-14 |
| AR-2 | 2026-12-12 | GitHub account compromise exposes key and DB credential | Accepted by maintainer (Christopher), 2026-12-14 |
| AR-3 | 2026-12-12 | GitHub cron timing is best effort | Accepted by maintainer (Christopher), 2026-12-14; mitigated by ADR-0009 (ingest starts the sync) |
| A1-1 | 2026-12-12 | Audit 1 (PR #4): capped or failed runs could leave weigh-ins outside the next look-back window | Fixed: window reaches back to the last complete run (max 30 days) |
| A1-2 | 2026-12-12 | Audit 1: Wyze cloud source read SDK `weight` (pounds) and mixed units | Fixed: adapter reads raw kg; `WYZE_MASS_UNIT` defaults to `kg` (ADR-0006) |
| A1-3 | 2026-12-12 | Audit 1: relay could send empty heartbeats without background read access | Fixed: worker sends nothing, so `relay_stale` fires |
| A1-4 | 2026-12-12 | Audit 1: database TLS does not verify the server certificate (`sslmode=require`) | Fixing (maintainer chose to close): `DATABASE_SSL_ROOT_CERT` enables `verify-full` |
| A1-5 | 2026-12-12 | Audit 1: relay token rotation could race an in-flight ingest | Fixed: token row locked `FOR UPDATE`; heartbeat matches the hash |
| A1-6 | 2026-12-12 | Audit 1: ingest buffered bodies without Content-Length before the size check | Fixed: streaming read stops at 64 KiB |
| A1-7 | 2026-12-12 | Audit 1: signing key setup files not git-ignored | Fixed: `.gitignore` |
| A1-8 | 2026-12-12 | Audit 1: APK signing secrets are repository-wide, readable from any branch by a repo writer | Fixing (maintainer chose to close): publish uses a main-only `app-signing` environment (named `release` in the original fix) |
| A2-1 | 2026-12-14 | Audit 2 (PR #10): Garmin web-cookie fallback login saved an unusable session over a working one | Fixed: `auth garmin` saves only bundles with DI access and refresh tokens |
| A2-2 | 2026-12-14 | Audit 2: database connections without `DATABASE_SSL_ROOT_CERT` did not verify the server | Fixed: the certificate is required for any non-local database |
| A2-3 | 2026-12-14 | Audit 2: key rotation wrote rows one by one and a running sync could write back with the old key | Fixed: rotation holds the run lease, uses one transaction, and saves are conditional on the key generation |
| A2-4 | 2026-12-14 | Audit 2: inbox pruning in `fetch` could delete weigh-ins not yet uploaded (dry runs, capped backfills) | Fixed: retention runs only after a successful live sync and keeps rows the ledger has not finished, up to 400 days |
| A2-5 | 2026-12-14 | Audit 2: pairing code saved and scheduled uploads before the user confirmed the destination project | Fixed: app asks to confirm the project ID first (relay 0.2.1) |
| A2-6 | 2026-12-14 | Audit 2: private-repository setup exposed production secrets to any collaborator | Fixed (docs): private setup limited to sole-collaborator repositories, with the risk stated |
