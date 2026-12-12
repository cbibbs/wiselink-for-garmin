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
 Wyze scale ──► Wyze cloud ──(hourly, GitHub Actions)──► WiseLink ──► Garmin Connect
                                                         │    ▲         (FIT weight upload,
                                                         ▼    │          like an Index scale)
                                         Supabase Postgres: encrypted tokens,
                                         dedupe ledger, run history
```

1. A GitHub Actions workflow runs every hour.
2. It loads your Wyze and Garmin session tokens from Supabase and decrypts
   them with a key that lives only in GitHub secrets.
3. It fetches recent Wyze scale records (default: last 72 hours).
4. Each record not yet synced is converted to a FIT weight-scale file with
   weight and whatever body composition the scale measured (body fat, water,
   muscle mass, bone mass, BMR, metabolic age, visceral fat rating, BMI) and
   uploaded to Garmin Connect.
5. It records each weigh-in in a ledger so nothing is ever posted twice, even
   across crashes and overlapping runs.
6. If anything fails, the workflow run fails and GitHub emails you.

The full specification is [SPEC.md](SPEC.md). Design decisions are in
[docs/adr](docs/adr) and summarized in the
[design review](docs/design-review.md).

## What you need

- A Wyze smart scale (Scale S, X, Ultra, or BodyScan models) set up in the Wyze app.
- A Wyze API key: sign in at the [Wyze developer console](https://developer-api-console.wyze.com/)
  and create a key. You get a **key ID** and an **API key**.
- A Garmin Connect account (MFA on or off both work).
- A GitHub account and a free [Supabase](https://supabase.com) project.
- Python 3.12 or newer on your own computer, for the one-time login.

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
available for private repositories: delete the `environment: production` line
from `.github/workflows/sync.yml` and add the secrets as repository secrets
instead.

Clone it to your computer and install:

```sh
git clone https://github.com/YOU/YOUR-REPO.git && cd YOUR-REPO
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes --no-deps -r requirements.lock
pip install --no-deps -e .
```

### 2. Database (Supabase)

1. In your Supabase project open **SQL Editor**, paste
   [`sql/001_schema.sql`](sql/001_schema.sql), and run it. It creates a
   `wiselink` schema and a `wiselink_sync` login role that can only read and
   write WiseLink's own tables.
2. Set a password for that role (generate a long random one):
   ```sql
   alter role wiselink_sync with password 'PASTE-A-LONG-RANDOM-PASSWORD';
   ```
3. Build the connection string. In Supabase click **Connect**, choose
   **Session pooler** (GitHub runners need IPv4), and copy the URI. Replace
   the user `postgres.PROJECTREF` with `wiselink_sync.PROJECTREF`, put in the
   role password, and add `?sslmode=require`:
   ```
   postgresql://wiselink_sync.PROJECTREF:PASSWORD@aws-0-REGION.pooler.supabase.com:5432/postgres?sslmode=require
   ```
4. Do **not** add the `wiselink` schema to the Data API's exposed schemas, and
   do not use the `service_role` key with WiseLink.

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

### 4. Log in once (on your computer)

```sh
wiselink auth wyze     # email, password, API key ID, API key, and a 2FA code if enabled
wiselink auth garmin   # email, password, and the MFA code Garmin sends, if enabled
```

Your passwords and API key are used once to obtain tokens and are **not
stored anywhere**. The resulting tokens are encrypted and saved in Supabase.

### 5. Check units and do a dry run

```sh
wiselink inspect       # shows your last two weeks of raw scale values
```

Compare the weights with the Wyze app. If they match in pounds, keep the
default `WYZE_MASS_UNIT=lb`; if they are in kilograms, set
`WYZE_MASS_UNIT=kg`. Then:

```sh
wiselink sync --dry-run
```

It lists what would be uploaded and writes nothing to Garmin.

### 6. GitHub configuration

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
`America/Detroit`), `WYZE_MASS_UNIT`, `LOOKBACK_HOURS`, `BACKFILL_DAYS`,
`MAX_UPLOADS_PER_RUN`, `WYZE_SCALE_MODEL`, `WYZE_FAMILY_MEMBER_ID`. See
[SPEC section 9](SPEC.md#9-configuration).

### 7. Turn it on

Go to **Actions**, enable workflows if asked, open **sync**, and click **Run
workflow**. Afterwards it runs every hour on its own. The first run also
backfills the last `BACKFILL_DAYS` (default 2) days.

### 8. Verify

Step on the scale, wait for it to appear in the Wyze app, then wait for the
next hourly run (or run the workflow by hand). In Garmin Connect, open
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

Tokens refresh automatically. If a refresh token expires or you change a
password, runs fail with `wyze_auth_expired` or `garmin_auth_expired`. Fix it
on your computer:

```sh
set -a && . ./.env && set +a
wiselink auth garmin    # or: wiselink auth wyze
```

The next run picks up the new tokens. Nothing needs to change in GitHub.

## Where secrets live

| What | Where | Notes |
|---|---|---|
| Wyze and Garmin passwords, Wyze API key | nowhere | used once by `auth`, never stored |
| Wyze and Garmin tokens | Supabase `wiselink.secret` | AES-256-GCM ciphertext only |
| Encryption key | GitHub environment secret, your password manager, local `.env` | never in Supabase |
| Database URL | GitHub environment secret, local `.env` | role limited to the `wiselink` schema |
| Alert URLs | GitHub environment secret | |

To revoke everything: change your Wyze and Garmin passwords (which kills the
tokens), delete the Wyze API key in the developer console, and drop the
`wiselink` schema and `wiselink_sync` role.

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

## Development

```sh
pip install --require-hashes --no-deps -r requirements.lock -r requirements-dev.lock
pytest -q
ruff check src tests && bandit -q -r src -c pyproject.toml
```

Database integration tests run when `WISELINK_TEST_DATABASE_URL` (as
`wiselink_sync`) and `WISELINK_TEST_ADMIN_URL` (as the owner) point at a
Postgres with `sql/001_schema.sql` applied.

Changes follow the spec: update [SPEC.md](SPEC.md) (and an ADR for a design
change) first, then code and tests.

## License

[MIT](LICENSE)
