# ADR-0001: Run on GitHub Actions cron

Status: Accepted (2026-12-12)

## Context
The brief lists GitHub Actions, Vercel Cron, Cloudflare Workers, and a home
machine. Requirements: hourly cadence (FR-1), free (NFR-1), Python libraries
with a native dependency (`curl_cffi`, required by garminconnect 0.3.x),
platform secret storage, and loud failure (FR-10).

## Options
| Option | Hourly on free tier | Python + native deps | Secrets | Failure visibility |
|---|---|---|---|---|
| GitHub Actions cron | Yes (best-effort timing) | Yes, full VM | Environment secrets | Failed-run email built in |
| Vercel Cron (Hobby) | **No.** Hobby cron is limited to once per day; hourly expressions fail deployment (Vercel docs, checked 2026-12-12) | Yes | Env vars | Must build |
| Cloudflare Workers | Yes | **No.** Python Workers run on Pyodide; `curl_cffi` is not available | Secrets | Must build |
| Home machine / Pi | Yes | Yes | Local files | Must build; brief prefers cloud |

## Decision
GitHub Actions scheduled workflow, hourly at a non-zero minute (`17 * * * *`)
to avoid the top-of-hour queue.

## Consequences
- Scheduling is best effort; delays of 5 to 30 minutes are normal. Acceptable
  against the "~1 hour" target.
- **Public repos get scheduled workflows disabled after 60 days with no
  repository activity** (GitHub docs). Mitigation: a monthly keepalive job in
  the same workflow re-enables the sync workflow through the REST API using
  `GITHUB_TOKEN` with `actions: write`. No third-party action is used for this.
- Backstop for "the job never ran": optional `HEALTHCHECK_URL` dead-man ping
  (healthchecks.io free tier), see ADR-0005.
- Logs of a public repo's workflow runs are public. This drives the logging
  rules in SPEC section 8.
