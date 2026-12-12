# Design review (2026-12-12)

Reviewer: Claude (implementer), per the brief's decision authority.
Inputs: build brief (2026-12-11), SPEC.md v1.0, current PyPI releases and
source of wyze-sdk 2.3.18 and garminconnect 0.3.22, current Vercel, GitHub,
and Supabase documentation. Maintainer answers (2026-12-12): Wyze **Scale Ultra**;
Garmin MFA status unknown, so MFA is assumed on; no runtime preference; MIT
approved; failure email is sufficient alerting.

## Decisions

| Topic | Brief recommendation | Decision | Deviation? |
|---|---|---|---|
| Runtime | GH Actions, Vercel, or Workers | GitHub Actions cron (ADR-0001) | No; Vercel ruled out (Hobby cron is daily only) |
| State | Supabase, RLS or service role | Supabase Postgres via dedicated role, non-exposed schema (ADR-0002) | **Yes:** no service-role key and no Data API. Smaller blast radius. |
| Token encryption | "if practical" | AES-256-GCM, key in GitHub secret (ADR-0003) | No |
| Wyze library | wyze-sdk | wyze-sdk 2.3.18 (ADR-0004) | No |
| Garmin library | garminconnect | garminconnect 0.3.22 (ADR-0004) | No |
| Garmin token store | `garmin_tokens.json` | serialized with `dumps()` into encrypted DB row | **Yes:** runners have no persistent disk |
| Passwords in CI | not specified | **never**; auth is local and interactive (FR-8) | Clarification |
| Dedupe | timestamp + record id | record id key, unique instant, pending state, Garmin reconciliation (SPEC 5) | Strengthened |
| Alerting | email or failed workflow | failed workflow + optional webhook + optional dead-man ping (ADR-0005) | Strengthened |
| Units | not specified | configurable, verified with `inspect`, plausibility guard (ADR-0006) | New |
| Backfill | optional | bounded `BACKFILL_DAYS`, capped uploads per run | No |

## Risks and how the design handles them

1. **Unofficial APIs change.** Fail loudly (FR-10), pin versions, Dependabot
   surfaces library fixes; README documents the paid fallback.
2. **Garmin SSO blocks datacenter IPs.** Scheduled runs never perform SSO
   login, only the DI token refresh. Login happens on the user's machine.
3. **Refresh token rotation lost on crash.** FR-9: persist before use.
4. **Duplicate weigh-ins in Garmin.** Pending state plus reconciliation against
   Garmin's own weigh-in list (SPEC 5).
5. **Timezone footgun.** Aware datetimes end-to-end, DST tests (SPEC 4.3).
6. **Silent stop.** Keepalive against the 60-day disable, dead-man ping.
7. **Wrong unit.** Plausibility rejection plus `inspect`.
8. **Public logs.** Logging rules and redaction filter (SPEC 8).

## Items requiring the maintainer's written acceptance

- AR-1: Wyze and Garmin access depends on unofficial APIs that may break or
  violate either vendor's terms of use.
- AR-2: Someone who controls the GitHub account that owns the repo can read
  both the encryption key and the database credential, and so the tokens.
- AR-3: GitHub cron timing is best effort; a weigh-in can take more than an
  hour to appear during GitHub load spikes.

## Audit checkpoints (Devin)

1. After the first working end-to-end sync.
2. Before declaring done. Findings are fixed, or accepted in writing by
   the maintainer and listed in `SECURITY.md`.
