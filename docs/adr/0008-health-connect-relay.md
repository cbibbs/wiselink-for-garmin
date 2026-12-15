# ADR-0008: Get weigh-ins from Android Health Connect through a phone relay

Status: Accepted (2026-12-12). Supersedes the Wyze-API source as the default
in ADR-0004. The Wyze-API source stays available as `WISELINK_SOURCE=wyze`.

## Context

During first setup the Wyze cloud login failed in ways WiseLink cannot fix:

- The login endpoint rate-limits **by IP** (HTTP 429). Other integrations see
  the same, sometimes for hours (ha-wyzeapi issue 999, Nov 2026).
- With correct, verified values it returned `code 1000 Invalid credentials` for
  an account that began as Google sign-in and uses **email-code 2FA**, which
  wyze-sdk does not support (it handles TOTP and SMS only).
- Every retry risks extending the block.

The Wyze Android app writes scale results to **Health Connect** (weight, body
fat, body water mass, bone mass, lean body mass, basal metabolic rate),
confirmed for recent Wyze scales by users on the Wyze forum. Paid iPhone
relays (for example Scale Relay) use the same pattern with Apple Health.

The Garmin side works from the server (tokens stored and verified).

## Decision

Add a **phone relay** source:

```
Wyze app ─► Health Connect ─► WiseLink Relay (Android app, hourly)
                                   │ HTTPS POST, bearer relay token
                                   ▼
                     Supabase Edge Function `wiselink-ingest`
                                   │ SET LOCAL ROLE wiselink_ingest
                                   ▼
                      wiselink.inbox  ◄── GitHub Actions sync (hourly) ─► Garmin
```

1. **Android app** (Kotlin, no Play Store; APK built by CI). Reads Health
   Connect body records from the last 7 days whose data origin is the Wyze
   app (package configurable), groups records within 2 minutes of a weight
   record into one weigh-in, and POSTs them. It sends a heartbeat on every run
   even with nothing new. It uses WorkManager (hourly, network required) and the
   Health Connect background-read permission.
2. **Edge Function** (`supabase/functions/wiselink-ingest`). JWT verification is
   off; it checks `Authorization: Bearer <relay token>` against a SHA-256 hash
   in `wiselink.relay_token` (constant-time compare), validates the payload, and
   inserts into `wiselink.inbox` (`on conflict do nothing`). It connects with the
   function's built-in database URL, but every statement runs after
   `SET LOCAL ROLE wiselink_ingest`, a NOLOGIN role that can only insert into
   `inbox` and read/update `relay_token`.
3. **Relay token** is generated on the user's computer by
   `wiselink relay-token`. Only its hash is stored. The plaintext is shown once,
   typed into the phone app, and kept there encrypted with an Android Keystore
   key. Leak impact: someone can insert fake weigh-ins (caught by plausibility
   checks, visible in Garmin) and spoof heartbeats. They cannot read anything.
4. **Sync job** reads `inbox` instead of the Wyze API when
   `WISELINK_SOURCE=relay`. Everything downstream (mapping, ledger, Garmin
   reconciliation, alerts) is unchanged. It also **alerts when the phone has
   not checked in for `RELAY_STALE_HOURS`** (default 26), since Android can stop
   background work silently.

## Consequences

- No Wyze credentials anywhere. No Wyze rate limits or 2FA problems.
- New dependency on the phone: Android may delay background work (Doze). The
  heartbeat alert makes that visible. The app also has a "Sync now" button.
- Latency depends on the Wyze app writing to Health Connect. Users report
  that it sometimes happens only when the Wyze app is opened.
- Health Connect has no muscle-mass, visceral-fat or metabolic-age types, so
  those fields are not available on this route. Lean body mass is **not** sent
  as muscle mass (they differ). Body water mass is converted to percent of
  weight for Garmin.
- More code to audit: one Edge Function (TypeScript) and one small Android app.
- Supply chain: the APK is built in CI from this repo on GitHub's runner (which
  ships the Android SDK), with Gradle dependency verification. The Edge
  Function pins its one import by exact version.

## Update (2026-12-14): Wyze writes only when opened

Testing showed the Wyze app writes a weigh-in to Health Connect only when the
app is opened, even with background location, nearby devices and unrestricted
battery allowed. Relay 0.3.0 adds a daily reminder notification after 6 AM
when Health Connect has no Wyze reading from today; tapping it opens Wyze and
schedules two follow-up syncs. Android does not let a background app open
another app, so a tap is the least the user can do.
