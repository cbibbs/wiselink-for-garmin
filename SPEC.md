# WiseLink for Garmin: Specification

Status: v2.0 (adds the Health Connect phone relay, ADR-0008)
Source of truth for behavior. Code, tests, and acceptance checks reference the
IDs below (for example `FR-4`, `SEC-2`). If implementation reality contradicts
this document, update this document first, then the code, and record the change
in the changelog at the bottom.

WiseLink for Garmin is unofficial. It is not affiliated with or endorsed by Wyze
Labs or Garmin. It uses private, reverse-engineered APIs that can change without
notice.

---

## 1. Scope

Copy each new weigh-in from one person's Wyze smart scale account into that same
person's Garmin Connect account, automatically, on infrastructure the person
already has, at zero marginal cost.

In scope: one Wyze account, one Garmin account, one scale user per deployment;
weight plus whatever body composition the scale reports and Garmin accepts;
optional bounded backfill.

Out of scope: multi-tenancy, a hosted service, any UI beyond logs and a status
command, two-way sync, deletion propagation (a weigh-in deleted in Wyze is not
deleted from Garmin), non-Wyze sources.

## 2. Functional requirements

| ID | Requirement |
|----|-------------|
| FR-1 | A scheduled job runs at a configurable cadence (default hourly) with no manual step per weigh-in; when configured, the ingest function also starts it on new weigh-ins (ADR-0009). |
| FR-2 | Each run fetches weigh-ins from the configured source (`WISELINK_SOURCE`: `relay`, the default, reads `wiselink.inbox` filled by the phone relay; `wyze` calls the Wyze cloud API) for the configured scale user in the window `[now - LOOKBACK_HOURS, now]` (default 72 h). On the first run the window starts at `now - BACKFILL_DAYS` (default 2 days, max 365). After failed or upload-capped runs the window reaches back to the start of the last complete run minus the look-back (at most 30 days), so nothing is skipped. A long look-back catches records the scale or phone uploads late. |
| FR-3 | Each record that is not already in the ledger as `synced` is mapped (section 4) and uploaded to Garmin Connect as a FIT weight-scale file. |
| FR-4 | A record is marked `synced` in the ledger only after Garmin returns a successful upload response with no reported import failure. |
| FR-5 | Dedupe (section 5): reruns, retries, crashes between upload and ledger write, and overlapping runs never produce a second Garmin weigh-in for one Wyze record. |
| FR-6 | Timestamps: the instant uploaded to Garmin equals the Wyze measurement instant. Displayed local time in Garmin matches the weigh-in time in the configured timezone (default `America/Detroit`), including across DST changes. |
| FR-7 | Records that fail validation (implausible weight, missing timestamp) are not uploaded; they are recorded in the ledger as `rejected` with a reason code and cause the run to alert once. |
| FR-8 | Tokens: Wyze and Garmin sessions are created once by an interactive local command (`wiselink auth wyze`, `wiselink auth garmin`), which supports MFA. Scheduled runs use and refresh stored tokens and never use account passwords. |
| FR-9 | Any rotated token is persisted (encrypted) before any further API call is made with it. |
| FR-10 | Failure is loud (section 7): a run that cannot complete exits non-zero, which fails the scheduled workflow and triggers platform notification, plus any configured alert channel. |
| FR-11 | A `wiselink status` command shows the last runs and ledger counts without printing secrets or health values. |
| FR-12 | A `wiselink inspect` command, run locally, shows which fields the user's scale reports and their raw units so the unit configuration can be verified. It is never run in CI. |
| FR-14 | Relay (ADR-0008): the Android app reads Health Connect body records written by the Wyze app (data origin configurable), groups them into weigh-ins, and POSTs them with a relay token to the `wiselink-ingest` Edge Function at least hourly, plus a heartbeat every run. |
| FR-15 | The sync run fails with category `relay_stale` when the relay's last heartbeat is older than `RELAY_STALE_HOURS` (default 26). |
| FR-16 | `wiselink relay-token` (local) creates a new relay token, stores only its SHA-256 hash, and prints the token once. |
| FR-13 | `wiselink sync --dry-run` performs fetch, mapping, and dedupe and logs what would be uploaded (timestamps and counts only), with no writes to Garmin or the ledger. It may still persist rotated tokens (FR-9 outranks dry-run, since losing a rotated token breaks the next run). |

## 3. Non-functional requirements

| ID | Requirement |
|----|-------------|
| NFR-1 | Cost: free tiers only (GitHub Actions on a public repo, Supabase free, optional healthchecks.io free). |
| NFR-2 | Latency: a weigh-in appears in Garmin within about one hour of reaching the Wyze cloud, subject to GitHub's best-effort scheduling. |
| NFR-3 | Run time under 2 minutes typical; job timeout 10 minutes. |
| NFR-4 | Configuration over hard-coding: timezone, cadence, look-back, backfill, scale user, unit, and alert destinations are configuration. Defaults are generic. |
| NFR-5 | Python 3.12+ (3.12 on the runner), dependencies pinned with hashes in `requirements.lock`; no third-party GitHub Actions. |
| NFR-6 | Small surface: one package, no web server, no inbound network listener. |
| NFR-7 | Rate limits: at most one Wyze token refresh per run, at most one Garmin weigh-in range query per run, uploads spaced by at least 1 s, and a cap of `MAX_UPLOADS_PER_RUN` (default 50) so a backfill spreads over runs. |

## 4. Data contract

(4.1 applies to `WISELINK_SOURCE=wyze`; 4.1b to `relay`.)

### 4.1 Source: Wyze scale record (wyze-sdk `ScaleRecord`)

Fields used. All may be `None` or `0` when the scale did not measure them; `0`
is treated as absent for every body-composition field.

| Wyze field | Meaning | Unit (to verify per FR-12) |
|---|---|---|
| `id` (`data_id`) | Wyze record id | string |
| `measure_ts` | measurement instant | Unix epoch milliseconds, UTC |
| `weight` | body weight | `WYZE_MASS_UNIT` (default `kg`, the API's raw unit, see ADR-0006) |
| `body_fat` | body fat | percent |
| `body_water` | body water | percent |
| `muscle` | muscle mass | `WYZE_MASS_UNIT` |
| `bone_mineral` | bone mass | `WYZE_MASS_UNIT` |
| `bmr` | basal metabolic rate | kcal/day |
| `metabolic_age` | metabolic age | years |
| `body_vfr` | visceral fat rating | index 1 to 59 |
| `bmi` | body mass index | kg/m² |
| `family_member_id` / `user_id` | scale user | string |

### 4.1b Source: relay inbox (Health Connect)

The phone sends, per weigh-in (JSON):

| Field | From Health Connect | Unit | Required |
|---|---|---|---|
| `id` | `WeightRecord.metadata.id` | string, 1 to 128 chars | yes |
| `time` | `WeightRecord.time` | ISO 8601 instant (UTC) | yes |
| `zone_offset_seconds` | `WeightRecord.zoneOffset` | seconds, -64800 to 64800 | no |
| `weight_kg` | `WeightRecord.weight` | kg | yes |
| `body_fat_pct` | `BodyFatRecord.percentage` within 2 min | percent | no |
| `body_water_kg` | `BodyWaterMassRecord.mass` within 2 min | kg | no |
| `bone_kg` | `BoneMassRecord.mass` within 2 min | kg | no |
| `lean_kg` | `LeanBodyMassRecord.mass` within 2 min | kg | no (stored, not sent to Garmin) |
| `bmr_kcal_day` | `BasalMetabolicRateRecord.basalMetabolicRate` within 2 min | kcal/day | no |
| `origin` | `metadata.dataOrigin.packageName` | string | yes |

The Edge Function rejects the whole request (HTTP 400) if it has more than
200 weigh-ins, a body over 64 KiB, or any value outside generous physical
bounds. The sync maps inbox rows to the 4.2 table with key `hc:<id>`, mass
unit kg, and `percent_hydration = body_water_kg / weight_kg * 100`.
`muscle_mass`, `visceral_fat_rating` and `metabolic_age` are not available
on this route.

### 4.2 Destination: Garmin FIT `weight_scale` message

Uploaded with `garminconnect.Garmin.add_body_composition`, the same FIT
mechanism Garmin Index scales use.

| FIT field | From | Transform | Valid range (else omitted) |
|---|---|---|---|
| `timestamp` | `measure_ts` | ms → aware UTC datetime, converted to `TIMEZONE`, passed as ISO 8601 with offset | required |
| `weight` (kg) | `weight` | mass unit → kg | 20 to 350 kg, else record `rejected` |
| `percent_fat` | `body_fat` | none | 1 to 75 |
| `percent_hydration` | `body_water` | none | 20 to 80 |
| `muscle_mass` (kg) | `muscle` | mass unit → kg | 5 to 200 kg and less than weight |
| `bone_mass` (kg) | `bone_mineral` | mass unit → kg | 0.5 to 10 kg |
| `basal_met` (kcal/day) | `bmr` | none | 500 to 5000 |
| `metabolic_age` | `metabolic_age` | round | 10 to 99 |
| `visceral_fat_rating` | `body_vfr` | round | 1 to 59 |
| `bmi` | `bmi` | none | 10 to 80 |

Not sent: `active_met`, `physique_rating`, `visceral_fat_mass`. Wyze does not
report them; WiseLink never fabricates values (prior art estimated
`active_met = bmr * 1.25`; rejected).

Out-of-range optional fields are dropped individually and counted in the run
summary; they do not block the weight upload.

### 4.3 Timezone rule (FR-6)

The Wyze timestamp is an absolute instant. WiseLink converts it to an aware
datetime and never passes a naive datetime to garminconnect (a naive one would
be localized with the Garmin profile timezone, which may differ from the
runner's). The FIT `timestamp` field is the UTC instant; Garmin renders it in
the account's timezone, exactly as for an Index scale. `TIMEZONE` is used for
logs, the dry-run listing, and Garmin day-range queries (section 5). Tests
cover a DST-boundary weigh-in (EST and EDT) and a late-evening weigh-in whose
UTC date is the next day.

## 5. Dedupe semantics

Identity key: `wyze:<record id>`. If a record has no id, `ts:<measure_ts ms>`.
The ledger also enforces uniqueness on the measurement instant, so the same
weigh-in cannot be posted under two keys.

Per record, inside a run that holds the run lease:

1. Look up the key. `synced` or `rejected`: skip.
2. If absent, insert as `pending`. If present as `pending` (a previous run
   crashed or failed between upload and confirmation), go to 3.
3. Reconcile against Garmin: one `get_weigh_ins` call per run covers the
   window's local dates. If Garmin already has a weigh-in within ±60 s of the
   instant and ±0.05 kg of the weight, mark `synced` (`reconciled`) without
   uploading.
4. Otherwise upload. On success mark `synced`. On failure leave `pending`,
   increment `attempts`, and fail the run.

Overlapping runs: the GitHub workflow uses a `concurrency` group, and the run
itself takes a database lease (`wiselink.run_lease`, 15-minute expiry). A run
that cannot take the lease exits 0 with a log line; the holder will finish.

Garmin's own behavior on a duplicate FIT weight upload is not documented and is
treated as "may create a duplicate". The reconciliation step exists so WiseLink
never relies on Garmin to dedupe.

## 6. Auth and token lifecycle

| Credential | Created by | Stored | Used by scheduled run | Rotation |
|---|---|---|---|---|
| Wyze email, password, TOTP | user | user's head or password manager only | no | user |
| Wyze API key id + key | Wyze developer console | entered once at `auth wyze`, not stored | no | user revokes in console |
| Wyze access + refresh token, user id | `wiselink auth wyze` | `wiselink.secret` row `wyze`, AES-256-GCM | yes | access token refreshed when older than 20 h or on an expired-token error; the rotated pair is persisted immediately (FR-9) |
| Garmin email, password, MFA code | user | not stored | no | user |
| Garmin DI token + refresh token | `wiselink auth garmin` | `wiselink.secret` row `garmin`, AES-256-GCM | yes | garminconnect refreshes when within 15 min of expiry; WiseLink persists `client.dumps()` after login and after the run if it changed |
| Relay token | `wiselink relay-token` | SHA-256 hash in `wiselink.relay_token`; plaintext only in the phone app, encrypted with an Android Keystore key | by the phone, on each POST | re-run `wiselink relay-token` (old token stops working immediately) |
| `WISELINK_ENCRYPTION_KEY` | user (`wiselink keygen`) | GitHub environment secret + user's password manager | yes | `wiselink rotate-key` |
| `DATABASE_URL` (role `wiselink_sync`) | user, in Supabase SQL | GitHub environment secret + local `.env` | yes | change role password |
| `ALERT_WEBHOOK_URL`, `HEALTHCHECK_URL` | user | GitHub environment secret | yes | regenerate at provider |

When refresh fails (refresh token expired or revoked), the run fails with a
message naming the command to run (`wiselink auth garmin` or `wiselink auth
wyze`). Re-authentication is local and interactive; the README documents it.

## 7. Failure and alerting

| Condition | Behavior |
|---|---|
| Any unhandled error, auth failure, upload failure, ledger write failure | exit code 1, failed workflow run (GitHub emails the workflow owner), webhook alert if configured, healthcheck `/fail` ping if configured |
| Rejected record (FR-7) | uploaded nothing for that record, run exits 1 once, record not retried |
| Lease held by another run | exit 0, log only |
| No new records | exit 0, healthcheck success ping |
| Workflow did not run at all (schedule delayed, disabled, Actions outage) | healthcheck.io-style dead-man alert after the grace period, if configured; the keepalive job prevents GitHub's 60-day schedule disable |

Alert text contains only: run outcome, error category (fixed vocabulary, for
example `garmin_auth_expired`), counts, and the workflow run URL. Never tokens,
emails, raw API bodies, or health values.

## 8. Threat model

Assets: Wyze and Garmin session tokens (full account access to health data and,
for Wyze, home devices such as cameras and locks); the encryption key; the
database credential; weigh-in health data in transit.

| Asset | Where | Who can read | If leaked | Mitigation |
|---|---|---|---|---|
| Wyze tokens | Supabase `wiselink.secret`, ciphertext | holder of `DATABASE_URL` **and** `WISELINK_ENCRYPTION_KEY` | Control of the Wyze account and all its devices until the refresh token is revoked (change password) | AES-GCM with row name as AAD; DB role limited to the `wiselink` schema; schema not exposed to the Supabase Data API; plaintext only in process memory |
| Garmin tokens | same, row `garmin` | same | Read/write Garmin health data until revoked (change password or sign out all sessions) | same |
| Encryption key | GitHub environment secret, user's password manager | repo admins, workflow runs on `main` in the `production` environment | Tokens readable only if DB access is also gained | environment limited to `main`; not available to fork PRs; masked in logs |
| `DATABASE_URL` | GitHub environment secret, local `.env` (git-ignored) | same | Read ledger (timestamps and weights), read ciphertext, tamper with ledger | least-privilege role: no access to `public`, `auth`, `storage`; cannot create objects; RLS enabled on all tables with no policies for `anon`/`authenticated` |
| Alert webhook URL | GitHub environment secret | same | Spam to the alert channel | alerts carry no sensitive data |
| Ledger data (weights) | Supabase | DB role, Supabase project owners | Personal health data exposure | stored minimally: instant, weight kg, status; no body composition stored |
| Relay token | phone (Keystore-encrypted); hash in DB | the phone app; anyone with DB access sees only the hash | Insert fake weigh-ins (plausibility checks, visible in Garmin), spoof heartbeat; no read access | rotate with `wiselink relay-token`; Edge Function compares in constant time and runs as NOLOGIN role `wiselink_ingest` (insert into `inbox`, read/update `relay_token` only) |
| GitHub dispatch token (optional, ADR-0009) | Supabase Edge Function secret | Supabase project owners, the ingest function | Start, cancel, re-run or delete workflow runs of this one repository; cannot read repository secrets or change code | fine-grained, single repository, Actions only, with an expiry; only the HTTP status is logged |
| Inbox (weights, body composition) | Supabase `wiselink.inbox` | `wiselink_sync`, `wiselink_ingest` (insert only), project owners | Personal health data exposure | not exposed via Data API; RLS on; rows deleted 30 days after sync |
| Logs | GitHub Actions logs (public repo: visible to anyone) | **public** | Anything logged is public | logs carry counts, timestamps rounded to minute, statuses only; redaction filter scrubs registered secret values; third-party loggers capped at WARNING |

Supply chain: dependencies pinned with hashes; no third-party GitHub Actions
(checkout and setup are shell steps); Dependabot for updates; CI runs `pip-audit` and `bandit`. Workflows
default to `permissions: contents: read`; only the keepalive job gets
`actions: write`. No `pull_request_target`. Secrets live in a `production`
environment restricted to the default branch, so fork PRs never see them.

Accepted risks (require the maintainer's written acceptance, see design review):
both APIs are unofficial; a compromise of the GitHub account owning the repo
yields both the key and the DB credential.

## 9. Configuration

All via environment variables (see `.env.example`).

| Name | Default | Notes |
|---|---|---|
| `DATABASE_URL` | required | Supabase session pooler URL for role `wiselink_sync`, `sslmode=require` |
| `DATABASE_SSL_ROOT_CERT` | required for a remote database | PEM of the database CA; connect with `sslmode=verify-full` (audits A1-4, A2-2) |
| `WISELINK_ENCRYPTION_KEY` | required | base64, 32 bytes |
| `WISELINK_SOURCE` | `relay` | `relay` (Health Connect phone relay) or `wyze` (Wyze cloud API) |
| `RELAY_STALE_HOURS` | `26` | 1 to 720; relay heartbeat age that fails the run |
| `TIMEZONE` | `America/Detroit` | IANA name |
| `LOOKBACK_HOURS` | `72` | 1 to 720 |
| `BACKFILL_DAYS` | `2` | 0 to 365, first run only |
| `MAX_UPLOADS_PER_RUN` | `50` | 1 to 500 |
| `WYZE_MASS_UNIT` | `kg` | `kg` only; `lb` is refused since v2.1 (ADR-0006) |
| `WYZE_SCALE_MODEL` | auto | product model, for example `WL_SC2`; auto picks the account's only scale |
| `WYZE_FAMILY_MEMBER_ID` | account user | for shared scales |
| `ALERT_WEBHOOK_URL` | unset | POST `{"text": ...}` (works with ntfy, Slack, Discord-compatible endpoints) |
| `HEALTHCHECK_URL` | unset | healthchecks.io ping URL |
| `LOG_LEVEL` | `INFO` | `DEBUG` never logs secrets but is not recommended in a public repo |

## 10. Acceptance criteria (from the brief) and how each is verified

| AC | Verified by |
|---|---|
| AC-1 new weigh-in appears in Garmin within ~1 h, with body composition | manual end-to-end check (README "Verify"), integration log |
| AC-2 Garmin timestamp matches local weigh-in time | unit tests `test_mapping.py::test_timezone_*`, `test_fit_timestamp_is_utc_instant`; manual check |
| AC-3 running twice creates no duplicates | `test_sync.py::test_rerun_*`, `test_crash_*`, `test_postgres.py::test_full_run_against_postgres`; manual double run |
| AC-4 no credentials in repo or logs | `gitleaks` in CI, `test_misc.py::test_redaction_*`, audit |
| AC-5 forced failure produces a visible alert | `test_sync.py::test_auth_failure_exits_nonzero`; manual: corrupt token, run workflow |
| AC-6 README documents architecture, secrets, re-auth, deviations | README review |

## Changelog

- 2026-12-12 v1.0: initial spec from the build brief; design review decisions recorded in ADR-0001..0007.
- 2026-12-12 v1.1: `DATABASE_URL` must log in as `wiselink_sync` (allowlist, parsed with the driver's parser; enforces ADR-0002); database connection failures report a fixed hint instead of a bare error (found during first setup).
- 2026-12-12 v2.0: Health Connect phone relay (ADR-0008) as default source: FR-14..16, data contract 4.1b, relay token and inbox in the threat model, `WISELINK_SOURCE` and `RELAY_STALE_HOURS`. Reason: Wyze cloud login rate limits and unsupported email-code 2FA during first setup.
