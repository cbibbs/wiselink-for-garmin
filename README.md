# WiseLink for Garmin

Automatically copy weigh-ins from a **Wyze smart scale** into **Garmin
Connect**, including body composition, on free infrastructure you control.

> **Unofficial.** WiseLink for Garmin is not affiliated with, endorsed by, or
> supported by Wyze Labs or Garmin. "Wyze" and "Garmin" are trademarks of their
> owners and are used here only to describe compatibility. It uses private,
> reverse-engineered APIs that can change or break at any time, and using them
> may conflict with either company's terms of service. Use at your own risk. If
> you need something that just works, paid services such as SmartScaleSync
> exist.

## How it works

```
 Wyze scale ─► Wyze app ─► Health Connect ─► WiseLink Relay app ──(hourly HTTPS)──► Supabase
                           (on your Android phone)                                 Edge Function
                                                                                        │
                                                                                        ▼
 Garmin Connect ◄──(FIT weight upload)── WiseLink sync ◄──(hourly, GitHub Actions)── Postgres inbox,
                                                                                    ledger, tokens
```

1. The Wyze app writes each weigh-in to Android **Health Connect**.
2. The **WiseLink Relay** app on the same phone reads the last 7 days of weight
   and body composition written by the Wyze app, once an hour, and posts them
   to an Edge Function in your own Supabase project. Each post also counts as a
   heartbeat.
3. A GitHub Actions workflow runs every hour, reads new weigh-ins from the
   Supabase inbox, converts each to a FIT weight-scale file, and uploads it to
   Garmin Connect with your stored Garmin session.
4. A ledger makes sure nothing is ever posted twice, even across crashes,
   overlapping runs and repeated relay posts.
5. If anything fails, or the phone has not checked in for 26 hours, the
   workflow run fails and GitHub emails you.

Why a phone relay? Wyze's cloud login API is rate limited per IP address and
does not support accounts that use emailed 2FA codes, so logging in from a
server is not dependable ([ADR-0008](docs/adr/0008-health-connect-relay.md)).
Reading the Wyze cloud directly is still supported; see
"[Wyze cloud source](#alternative-wyze-cloud-source)".

What reaches Garmin: weight, body fat %, body water %, bone mass and BMR.
Health Connect has no muscle mass, visceral fat or metabolic age, so those are
not sent.

The full specification is [SPEC.md](SPEC.md). Design decisions are in
[docs/adr](docs/adr) and summarized in the
[design review](docs/design-review.md).

## What you need

- A Wyze smart scale set up in the Wyze app on an **Android phone** (Android 10
  or newer), with Health Connect sharing turned on in the Wyze app.
  To check: open Health Connect, **App permissions → Wyze** should be allowed
  to write Weight and body measurements, and **Data and access → Body
  measurements → Weight** should list your weigh-ins.
- A Garmin Connect account (MFA on or off both work).
- A GitHub account and a free [Supabase](https://supabase.com) project.
- Python 3.12 or newer on your own computer, for the one-time setup commands.

Cost: $0. An hourly run takes about a minute, which fits GitHub's free tier
for public and private repos.

## Setup

### 1. Get your own copy

Fork this repository, or create a new repository from it.

Public or private? **Public** works on GitHub's free plan as written: it
supports the `production` environment that scopes the secrets to your default
branch. WiseLink's logs contain no secrets or weights, but workflow logs of a
public repository are visible to anyone, so they do show when runs happen.
**Private** hides the logs, but on the free plan environments are not
available for private repositories, so the secrets would have to be
repository secrets. Anyone with write access can then read them by pushing a
workflow to any branch. Only do this if you are the repository's sole
collaborator, and never add collaborators to it later: delete the
`environment:` lines from `.github/workflows/sync.yml` and
`.github/workflows/android.yml` and add the secrets as repository secrets.
Otherwise use a public repository or a paid plan that supports environments
on private repositories.

Clone it to your computer and install:

```sh
git clone https://github.com/YOU/YOUR-REPO.git && cd YOUR-REPO
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock
pip install --no-deps -e .
```

### 2. Database (Supabase)

1. In your Supabase project open **SQL Editor**, paste
   [`sql/001_schema.sql`](sql/001_schema.sql), and run it. Then do the same
   with [`sql/002_relay.sql`](sql/002_relay.sql) and
   [`sql/003_dispatch.sql`](sql/003_dispatch.sql). They create a `wiselink`
   schema, a `wiselink_sync` login role that can only use WiseLink's own
   tables, and a `wiselink_ingest` role (no login) that can only add rows to
   the relay inbox.
2. Set a password for the sync role (generate a long random one):
   ```sql
   alter role wiselink_sync with password 'PASTE-A-LONG-RANDOM-PASSWORD';
   ```
3. Build the connection string. In Supabase click **Connect**, open the
   **Direct / Connection string** tile, choose **Session pooler** (GitHub
   runners need IPv4), and copy the URI. Replace the user
   `postgres.PROJECTREF` with `wiselink_sync.PROJECTREF`, put in the role
   password, and add `?sslmode=require`:
   ```
   postgresql://wiselink_sync.PROJECTREF:PASSWORD@aws-0-REGION.pooler.supabase.com:5432/postgres?sslmode=require
   ```
4. Do **not** add the `wiselink` schema to the Data API's exposed schemas, and
   do not use the `service_role` key with WiseLink.
4a. Verify the server's certificate: in Supabase open **Database → Settings**
   (`https://supabase.com/dashboard/project/PROJECTREF/database/settings`),
   and under **SSL Configuration** download the certificate
   (`prod-ca-2021.crt`). Its text
   (`-----BEGIN CERTIFICATE-----` ...) goes into `DATABASE_SSL_ROOT_CERT`: a
   `production` environment **variable** in GitHub (it is public, not a
   secret) and, for local commands, your `.env` (on one line with `\n` for
   line breaks, or exported from the file). With it WiseLink connects with
   `sslmode=verify-full`. It is required: without it WiseLink refuses to
   connect to a remote database.
5. Deploy the ingest function with the
   [Supabase CLI](https://supabase.com/docs/guides/cli):
   ```sh
   supabase functions deploy wiselink-ingest --project-ref PROJECTREF --no-verify-jwt
   ```
   It needs no secrets of its own: it uses Supabase's built-in database URL
   and immediately switches to the `wiselink_ingest` role. JWT verification is
   off because the relay authenticates with its own token (checked by hash).
6. Recommended: let the ingest function start the Garmin sync (ADR-0009).
   GitHub's hourly schedule is best effort and often skips runs. Create a
   [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new)
   with **Repository access: Only select repositories** → this repository,
   **Permissions → Actions: Read and write** (nothing else), and an
   expiry you will remember. In Supabase open **Edge Functions → Secrets**
   and add `GITHUB_DISPATCH_TOKEN` (the token) and `GITHUB_REPOSITORY`
   (`OWNER/REPO`). The function then starts a sync within a minute or two of
   a new weigh-in, and at most hourly on the phone's check-ins otherwise.
   Without these secrets it only stores weigh-ins and the schedule does the
   rest.

### 3. Local configuration

```sh
cp .env.example .env
wiselink keygen      # prints a new encryption key
```

Put the connection string and the key into `.env` (it is git-ignored). Save
the key in your password manager too: without it the stored tokens cannot be
decrypted. Then load it:

```sh
set -a && . ./.env && set +a
```

### 4. Log in to Garmin and create the relay pairing code (on your computer)

```sh
pip install --require-hashes --no-deps -r requirements-qr.lock  # optional: QR code in the terminal
wiselink auth garmin   # email, password, and the MFA code Garmin sends, if enabled
wiselink relay-token   # prints a new pairing code (and QR code) once; only the token's hash is stored
```

Your Garmin password is used once to obtain tokens and is **not stored
anywhere**. The resulting tokens are encrypted and saved in Supabase. Keep the
pairing code on screen for the next step (running `relay-token` again replaces
it). The pairing code is one line, `wiselink-pair v1 <ingest URL> <token>`,
with the ingest URL worked out from `DATABASE_URL` (or pass `--url`), so
nothing needs to be typed on the phone. It is not a link on purpose: another
app could claim a link and receive the token.

### 5. Install the relay app on your phone

1. Download the latest `wiselink-relay-*.apk` from this repository's
   **Releases** (or build it: `cd android && ./gradlew assembleDebug`). The
   release notes list its SHA-256. Allow your browser to install apps when
   Android asks, and choose "Install anyway" if Play Protect asks.
2. Open **WiseLink Relay**. It shows a four-step setup checklist; each step
   turns green when it is done.
   1. **Connect to your WiseLink server**: scan the QR code from step 4 with
      the phone's camera and tap **Copy text** (or send yourself the pairing
      code any way you like), then tap **Paste pairing code**. The app clears
      the clipboard afterwards. **Enter manually** still takes the URL and
      token separately.
   2. **Allow Health Connect access**: allow all items, including **Access
      data in the background**.
   3. **Wyze is sharing weigh-ins**: shows your latest weigh-in from the Wyze
      app. If there is none in the last 3 days, open the Wyze app >
      your scale > Settings > **Authorize 3rd Party Apps** > Health Connect,
      turn sharing back on, then step on the scale. (Wyze can silently stop
      writing to Health Connect; this re-enables it.)
   4. **Keep syncing in the background**: tap **Allow** so Android doesn't
      pause the hourly sync to save battery.
3. Tap **Sync now**. "Last sync" should say how many weigh-ins were sent.
   `wiselink status` on your computer shows the relay's last check-in.

**Wyze only writes to Health Connect when its app is opened.** A weigh-in
stays in the Wyze app until then, however its battery and location settings
are set. So from 6 AM, if no Wyze reading from today has reached Health
Connect, the relay shows one notification a day: **Weighed in today? Tap to
open Wyze**. Tapping it opens Wyze and the relay syncs again 2 and 8 minutes
later. Allow notifications when the app asks; turn the reminder off in
Android's notification settings for WiseLink Relay.

The scale app is `com.hualai` (the Wyze app) by default; **Enter manually** >
**Find scale app** lists which apps wrote weights if you need another.

### 6. Relay app signing key (only if you publish your own APK)

Android only installs an update over the relay app if both are signed with the
same key, so the release workflow signs with a key you keep in GitHub secrets.
Create it once on your computer (macOS and Linux have `openssl`):

```sh
openssl req -x509 -newkey rsa:3072 -nodes -days 10000 -subj "/CN=WiseLink Relay" \
  -keyout relay-key.pem -out relay-cert.pem
openssl pkcs12 -export -name relay -inkey relay-key.pem -in relay-cert.pem -out relay.p12
base64 < relay.p12 | tr -d '\n' > relay.p12.b64
```

`pkcs12 -export` asks for a password: generate a long random one. In
**Settings → Environments → New environment**, create `app-signing`, set
**Deployment branches** to your default branch only, and add environment
secrets `RELAY_KEYSTORE_B64` (the contents of `relay.p12.b64`) and
`RELAY_KEYSTORE_PASSWORD`. Keeping them in a branch-restricted environment
means a workflow on any other branch cannot read the signing key. Save `relay.p12` and the password in your password
manager, then delete the four files. Publish with **Actions → android → Run
workflow** on `main` with **publish** ticked.

### 7. GitHub configuration

In your repository go to **Settings → Environments → New environment**, name
it `production`, and under **Deployment branches** allow only your default
branch. Add these **environment secrets**:

| Secret | Value |
|---|---|
| `DATABASE_URL` | the connection string from step 2 |
| `WISELINK_ENCRYPTION_KEY` | the key from step 3 |
| `HEALTHCHECK_URL` | optional, see "Alerts" |
| `ALERT_WEBHOOK_URL` | optional, see "Alerts" |

Optional **environment variables** (same page): `TIMEZONE` (default
`America/Detroit`), `RELAY_STALE_HOURS` (default 26), `LOOKBACK_HOURS`,
`BACKFILL_DAYS`, `MAX_UPLOADS_PER_RUN`, and for the Wyze cloud source
`WISELINK_SOURCE=wyze`, `WYZE_MASS_UNIT`, `WYZE_SCALE_MODEL`,
`WYZE_FAMILY_MEMBER_ID`. See
[SPEC section 9](SPEC.md#9-configuration).

### 8. Turn it on

Go to **Actions**, enable workflows if asked, open **sync**, and click **Run
workflow**. Afterwards it runs when the relay delivers a new weigh-in (if
step 2.6 is set up) and on GitHub's hourly schedule. The first run also
backfills the last `BACKFILL_DAYS` (default 2) days.

### 9. Verify

Step on the scale and wait for it to appear in the Wyze app. Then tap **Sync
now** in the relay app and run the **sync** workflow by hand (or wait for the
next hourly runs). In Garmin Connect, open
**Health Stats → Weight**: the weigh-in should be there at the same local time,
with body composition. Run the workflow again: no duplicate appears.
`wiselink status` shows recent runs.

## Alerts

- **Always on:** any failure fails the workflow run, and GitHub emails you
  (check **Settings → Notifications → Actions** on your GitHub account).
- **Recommended:** a free [healthchecks.io](https://healthchecks.io) check with
  period 1 hour and grace 2 hours. Put its ping URL in `HEALTHCHECK_URL`. This
  also alerts you if the workflow stops running entirely.
- **Optional:** `ALERT_WEBHOOK_URL` receives `{"text": "..."}` on failure (for
  example an [ntfy](https://ntfy.sh) topic URL).

Alerts contain only the outcome, an error category, counts, and a link to the
run. Never tokens or weights.

## When tokens die: re-authenticate

Tokens refresh automatically. If the Garmin refresh token expires or you change
your password, runs fail with `garmin_auth_expired`. Fix it on your computer:

```sh
set -a && . ./.env && set +a
wiselink auth garmin
```

The next run picks up the new tokens. Nothing needs to change in GitHub.

If runs fail with `relay_stale`, the phone has not checked in for
`RELAY_STALE_HOURS`: open the relay app and look at "Last sync". A `401` there
means the token was replaced; run `wiselink relay-token` and paste the new pairing code.
`relay_not_configured` means `wiselink relay-token` was never run.

## Where secrets live

| What | Where | Notes |
|---|---|---|
| Wyze and Garmin passwords, Wyze API key | nowhere | used once by `auth`, never stored |
| Wyze and Garmin tokens | Supabase `wiselink.secret` | AES-256-GCM ciphertext only |
| Relay token | the relay app (encrypted with an Android Keystore key, excluded from backups) | Supabase stores only its SHA-256 |
| Encryption key | GitHub environment secret, your password manager, local `.env` | never in Supabase |
| Database URL | GitHub environment secret, local `.env` | role limited to the `wiselink` schema |
| Alert URLs | GitHub environment secret | |
| GitHub dispatch token (optional) | Supabase Edge Function secret | fine-grained, this repository, Actions only |

To revoke everything: change your Garmin (and Wyze) password, which kills the
tokens, delete any Wyze API key in the developer console, delete the
`wiselink-ingest` function, uninstall the relay app, and drop the `wiselink`
schema and the `wiselink_sync` and `wiselink_ingest` roles. To revoke only the
phone, run `wiselink relay-token` (the old token stops working at once).

Rotate the encryption key with:

```sh
WISELINK_NEW_ENCRYPTION_KEY="$(wiselink keygen)" wiselink rotate-key
```

then update the secret in GitHub and your `.env`.

## Deviations from the original build brief

This project started from a build brief that recommended a stack. Where the
implementation differs, the reasons are recorded:

- **Supabase access uses a dedicated Postgres role, not the `service_role`
  key or the Data API** ([ADR-0002](docs/adr/0002-state-supabase-postgres.md)).
  Smaller blast radius if the credential leaks.
- **Garmin tokens are stored encrypted in the database, not in
  `garmin_tokens.json`**, because GitHub runners have no persistent disk.
- **Vercel Cron was rejected**: the Hobby plan only allows daily cron jobs
  ([ADR-0001](docs/adr/0001-runtime-github-actions.md)).
- **No third-party GitHub Actions**, for supply-chain auditability
  ([ADR-0004](docs/adr/0004-libraries.md)).
- **Units are configurable and verified** with `wiselink inspect`
  ([ADR-0006](docs/adr/0006-wyze-units.md)).
- **Weigh-ins come from Android Health Connect through a small relay app, not
  the Wyze cloud API**, because Wyze's login is IP rate limited and rejects
  emailed 2FA codes ([ADR-0008](docs/adr/0008-health-connect-relay.md)). Garmin
  gets weight, body fat, water, bone mass and BMR, but not muscle mass,
  visceral fat or metabolic age. The APK is sideloaded from GitHub Releases, signed with a key kept in your repository secrets.

## Alternative: Wyze cloud source

Set the environment variable `WISELINK_SOURCE=wyze` to read the Wyze cloud
directly instead of the relay. You need a Wyze API key from the
[Wyze developer console](https://developer-api-console.wyze.com/) and a Wyze
account that signs in with email and password (not Google or Apple) and uses
no 2FA or authenticator-app/SMS 2FA. Then run `wiselink auth wyze` in step 4
and check units with `wiselink inspect`: it shows the raw values, which should
be kilograms (the default `WYZE_MASS_UNIT=kg`). If login fails with HTTP
429, Wyze has rate limited your IP address; wait several hours before trying
again.

## Development

```sh
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
pytest -q
ruff check src tests && bandit -q -r src -c pyproject.toml
```

Database integration tests run when `WISELINK_TEST_DATABASE_URL` (as
`wiselink_sync`) and `WISELINK_TEST_ADMIN_URL` (as the owner) point at a
Postgres with `sql/001_schema.sql` to `sql/003_dispatch.sql` applied. The
ingest function is tested with Deno from `supabase/functions/wiselink-ingest`
(`deno test --allow-env --allow-net`); the relay app with
`cd android && ./gradlew testDebugUnitTest lintDebug`.

Changes follow the spec: update [SPEC.md](SPEC.md) (and an ADR for a design
change) first, then code and tests.

## License

[MIT](LICENSE)
