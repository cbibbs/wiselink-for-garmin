"""Command line entry point: ``wiselink <command>``."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import re
import sys
from datetime import UTC, datetime, timedelta

from . import __version__, crypto
from . import log as wlog
from .alerts import notify
from .config import Settings
from .errors import ConfigError, WiseLinkError, WyzeAuthError
from .store import PostgresStore, SecretBox, SecretRow

log = logging.getLogger("wiselink")

DISCLAIMER = (
    "WiseLink for Garmin is unofficial and not affiliated with or endorsed by "
    "Wyze Labs or Garmin. It uses private APIs that may break."
)


def _in_ci() -> bool:
    return bool(os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"))


def _open(settings: Settings) -> tuple[PostgresStore, SecretBox]:
    settings.require_runtime()
    wlog.register_secret(settings.encryption_key)
    wlog.register_secret(settings.database_url)
    key = crypto.parse_key(settings.encryption_key)
    store = PostgresStore(settings.database_url or "", settings.database_ssl_root_cert)
    return store, SecretBox(store, key)


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    from .garmin_sink import GarminSink
    from .store import RunCounts
    from .sync import RunResult, run_sync
    from .wyze_source import WyzeSource

    try:
        store, box = _open(settings)
    except WiseLinkError as e:
        log.error("run failed: %s", e.category)
        result = RunResult("failed", e.category, RunCounts())
    else:
        try:
            if settings.source == "relay":
                from .relay_source import RelaySource

                source = RelaySource(store, stale_hours=settings.relay_stale_hours)
                mass_unit = "kg"
            else:
                source = WyzeSource(
                    box,
                    scale_model=settings.wyze_scale_model,
                    family_member_id=settings.wyze_family_member_id,
                )
                mass_unit = settings.wyze_mass_unit
            result = run_sync(
                settings,
                store,
                source,
                GarminSink(box),
                now=datetime.now(UTC),
                dry_run=args.dry_run,
                mass_unit=mass_unit,
            )
        except WiseLinkError as e:  # lease or ledger failure before the run started
            log.error("run failed: %s", e.category)
            result = RunResult("failed", e.category, RunCounts())
        else:
            if settings.source == "relay" and not args.dry_run and result.outcome == "ok":
                try:
                    source.prune()
                except WiseLinkError as e:
                    log.warning("inbox retention skipped (%s)", e.category)
        finally:
            store.close()
    if not args.dry_run:
        notify(settings, result.outcome, result.category, result.counts)
    return result.exit_code


def _prompt(label: str, secret: bool = False) -> str:
    value = (getpass.getpass if secret else input)(f"{label}: ").strip()
    if not value:
        raise ConfigError(f"{label} is required")
    return value


def wyze_login_reason(exc: Exception) -> str:
    """Explain a failed Wyze login using only Wyze's short error fields
    (code and message), never the full response."""
    data = getattr(exc, "response", None)
    body = None
    if data is not None and hasattr(data, "json"):
        try:
            body = data.json()
        except ValueError:
            body = None
    elif isinstance(data, dict):
        body = data
    status = getattr(data, "status_code", None)
    parts = []
    if status:
        parts.append(f"HTTP {status}")
    if isinstance(body, dict):
        for k in ("code", "errorCode"):
            if body.get(k) not in (None, ""):
                parts.append(f"code {body[k]}")
                break
        for k in ("description", "msg", "message"):
            if isinstance(body.get(k), str) and body[k]:
                parts.append(body[k][:200])
                break
    text = " ".join(parts) or type(exc).__name__
    low = text.lower()
    if status == 429 or "too many" in low:
        text += ". Wyze is rate-limiting logins: wait at least 30 minutes before trying again (retries extend it)."
    elif "userislocked" in low:
        text += ". The Wyze account is locked: sign in to the Wyze app or contact Wyze support to unlock it first."
    elif "usernameorpassworderror" in low or "user name or password" in low or "password" in low:
        text += (
            ". Check the Wyze password. Accounts created with Google or Apple sign-in need a password "
            "set first (Forgot password in the Wyze app)."
        )
    elif "key" in low or "api" in low:
        text += ". Check the API key ID and key at https://developer-api-console.wyze.com/."
    return text


def wyze_login_category(exc: Exception) -> str:
    data = getattr(exc, "response", None)
    if getattr(data, "status_code", None) == 429 or "too many" in wyze_login_reason(exc).lower().split(".")[0]:
        return "wyze_rate_limited"
    return "wyze_login_failed"


def cmd_auth_wyze(settings: Settings, args: argparse.Namespace) -> int:
    from wyze_sdk import Client

    from .wyze_source import ROW_NAME, bundle_from_client

    if _in_ci():
        raise ConfigError("auth commands are interactive; run them on your own computer")
    store, box = _open(settings)
    print(DISCLAIMER)
    print("Create an API key at https://developer-api-console.wyze.com/ first.")
    print("Your password and API key are used once to get tokens and are not stored.")
    try:
        client = Client(
            email=_prompt("Wyze email"),
            password=_prompt("Wyze password", secret=True),
            key_id=_prompt("Wyze API key ID", secret=True),
            api_key=_prompt("Wyze API key", secret=True),
        )  # wyze-sdk asks for a 2FA code itself if the account needs one
    except ConfigError:
        raise
    except Exception as e:
        raise WyzeAuthError("Wyze login failed: " + wyze_login_reason(e), category=wyze_login_category(e)) from e
    scales = client.scales.list()
    model = settings.wyze_scale_model
    if not model:
        models = sorted({s.product.model for s in scales if getattr(s, "product", None)})
        if len(models) == 1:
            model = models[0]
        elif models:
            print("Scales on this account: " + ", ".join(models))
            model = _prompt("Which model should be synced")
        else:
            raise ConfigError("no Wyze scale found on this account")
    box.save(ROW_NAME, bundle_from_client(client, model))
    store.close()
    print(f"Wyze session stored (encrypted). Scale model: {model}")
    return 0


def cmd_auth_garmin(settings: Settings, args: argparse.Namespace) -> int:
    from garminconnect import Garmin

    from .garmin_sink import ROW_NAME, reusable_garmin_tokens

    if _in_ci():
        raise ConfigError("auth commands are interactive; run them on your own computer")
    store, box = _open(settings)
    print(DISCLAIMER)
    print("Your password is used once to get tokens and is not stored.")
    api = Garmin(
        email=_prompt("Garmin email"),
        password=_prompt("Garmin password", secret=True),
        prompt_mfa=lambda: _prompt("Garmin MFA code"),
    )
    api.login()
    tokens = api.client.dumps()
    if not reusable_garmin_tokens(tokens):
        # Garmin can fall back to a web-cookie session that garminconnect
        # cannot serialize; saving it would replace a working session with
        # one the schedule cannot restore (audit A2-1).
        store.close()
        raise ConfigError(
            "Garmin signed in, but only with a browser-style session that cannot be reused unattended. "
            "Your stored Garmin session was left unchanged; try again later."
        )
    box.save(ROW_NAME, {"tokens": tokens})
    store.close()
    print("Garmin session stored (encrypted).")
    return 0


def cmd_inspect(settings: Settings, args: argparse.Namespace) -> int:
    from .mapping import measured_at
    from .wyze_source import WyzeSource

    if _in_ci():
        raise ConfigError("inspect prints health data and must not run in CI")
    store, box = _open(settings)
    now = datetime.now(UTC)
    if settings.source == "relay":
        from .relay_source import inbox_to_record

        records = [inbox_to_record(r) for r in store.inbox_rows(now - timedelta(days=args.days), now)]
    else:
        source = WyzeSource(box, scale_model=settings.wyze_scale_model, family_member_id=settings.wyze_family_member_id)
        records = source.fetch(now - timedelta(days=args.days), now)
    fields = (
        "weight",
        "body_fat",
        "body_water",
        "muscle",
        "bone_mineral",
        "bmr",
        "metabolic_age",
        "body_vfr",
        "bmi",
    )
    print(f"{len(records)} record(s) in the last {args.days} day(s). Compare with the Wyze app to confirm units.")
    for r in records:
        when = measured_at(r)
        local = when.astimezone(settings.timezone).strftime("%Y-%m-%d %H:%M %Z") if when else "?"
        values = ", ".join(f"{f}={r.get(f) if isinstance(r, dict) else getattr(r, f, None)}" for f in fields)
        print(f"- {local}: {values}")
    if settings.source == "wyze":
        print(f"WYZE_MASS_UNIT is currently '{settings.wyze_mass_unit}'.")
    else:
        print("Relay values are in kg; body_water is shown as percent of weight.")
    store.close()
    return 0


INGEST_FUNCTION = "wiselink-ingest"
_REF_RE = re.compile(r"^[a-z0-9]{20}$")
# Must match Pairing.validUrl in the relay app.
_INGEST_URL_RE = re.compile(r"^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?\.supabase\.co/functions/v1/[a-z0-9-]+$")
PAIRING_PREFIX = "wiselink-pair v1"


def valid_ingest_url(url: str) -> bool:
    return bool(_INGEST_URL_RE.fullmatch(url))


def ingest_url_from_database_url(database_url: str | None) -> str | None:
    """The relay's ingest URL, from the Supabase project ref in DATABASE_URL
    (pooler user ``wiselink_sync.<ref>`` or direct host ``db.<ref>.supabase.co``)."""
    if not database_url:
        return None
    from psycopg.conninfo import conninfo_to_dict

    try:
        info = conninfo_to_dict(database_url)
    except Exception:
        return None
    user = str(info.get("user") or "")
    host = str(info.get("host") or "")
    ref = user.split(".", 1)[1] if "." in user else ""
    if not _REF_RE.match(ref):
        m = re.match(r"^db\.([a-z0-9]{20})\.supabase\.co$", host)
        ref = m.group(1) if m else ""
    if not _REF_RE.match(ref):
        return None
    return f"https://{ref}.supabase.co/functions/v1/{INGEST_FUNCTION}"


def pairing_code(ingest_url: str, token: str) -> str:
    """One line the relay app accepts by paste (e.g. after a camera QR scan).
    Deliberately not a URI: a link could be opened by another app that claims
    its scheme, and that app would receive the token."""
    return f"{PAIRING_PREFIX} {ingest_url} {token}"


def _print_qr(text: str) -> bool:
    try:
        import segno  # optional: pip install segno
    except ImportError:
        return False
    segno.make(text, error="m").terminal(compact=True)
    return True


def cmd_relay_token(settings: Settings, args: argparse.Namespace) -> int:
    from .relay_source import new_relay_token

    if _in_ci():
        raise ConfigError("relay-token prints a secret; run it on your own computer")
    ingest_url = args.url or ingest_url_from_database_url(settings.database_url)
    # Check before rotating: a code the phone would reject must not cut off the old token.
    if args.url and not valid_ingest_url(args.url):
        raise ConfigError(
            "--url must look like https://<project-ref>.supabase.co/functions/v1/wiselink-ingest (no trailing slash)"
        )
    store, _ = _open(settings)
    token, digest = new_relay_token()
    store.set_relay_token_hash(digest)
    store.close()
    print("New relay token (any previous token stops working now). Keep it private.")
    print()
    if not ingest_url:
        print(f"  Token: {token}")
        print()
        print("Couldn't work out the ingest URL from DATABASE_URL. In the WiseLink Relay app, tap")
        print("Enter manually and use https://<your-project-ref>.supabase.co/functions/v1/wiselink-ingest")
        print("(or rerun with --url to get a pairing code).")
        return 0
    code = pairing_code(ingest_url, token)
    print("In the WiseLink Relay app, step 1 (Connect): scan this QR code with your phone's")
    print("camera, tap Copy text, then tap Paste pairing code. Or type/send the line below.")
    print()
    if not _print_qr(code):
        print("  (For a scannable QR code: pip install --require-hashes --no-deps -r requirements-qr.lock,")
        print("  then run this command again.)")
        print()
    print(f"  {code}")
    print()
    ref = ingest_url.split("//", 1)[1].split(".", 1)[0]
    print(f"The app will ask you to confirm project {ref}; only accept that ID.")
    print(f"Manual entry: URL {ingest_url}")
    print(f"              token {token}")
    return 0


def cmd_status(settings: Settings, args: argparse.Namespace) -> int:
    store, _ = _open(settings)
    st = store.status()
    store.close()
    print("Ledger:", ", ".join(f"{k}={v}" for k, v in sorted(st["ledger"].items())) or "empty")
    for name, updated in sorted(st["secrets_updated"].items()):
        print(f"Secret '{name}' last stored {updated:%Y-%m-%d %H:%M %Z}")
    relay = st.get("relay")
    if relay:
        seen = relay["last_seen_at"]
        when = seen.astimezone(settings.timezone).strftime("%Y-%m-%d %H:%M %Z") if seen else "never"
        print(f"Phone relay last checked in: {when} (sent {relay['last_count'] or 0} weigh-in(s))")
    print("Recent runs:")
    for started, outcome, category, fetched, uploaded, reconciled, rejected in st["runs"]:
        local = started.astimezone(settings.timezone).strftime("%Y-%m-%d %H:%M %Z")
        print(
            f"  {local} {outcome or 'running'} {category or ''} fetched={fetched} "
            f"uploaded={uploaded} reconciled={reconciled} rejected={rejected}"
        )
    return 0


def cmd_keygen(settings: Settings, args: argparse.Namespace) -> int:
    print(crypto.generate_key())
    return 0


def cmd_rotate_key(settings: Settings, args: argparse.Namespace) -> int:
    new_key = crypto.parse_key(os.environ.get("WISELINK_NEW_ENCRYPTION_KEY"))
    store, _box = _open(settings)
    old_key = crypto.parse_key(settings.encryption_key)
    holder = f"rotate-key-{os.getpid()}"
    # Hold the run lease so no sync starts mid-rotation, and rotate every row
    # in one transaction, each only if still in the generation read here; a
    # sync that loaded the old key cannot write back afterwards (audit A2-3).
    if not store.acquire_lease(holder):
        store.close()
        raise ConfigError("a sync is running; try again in a few minutes")
    try:
        rows: dict[str, tuple[SecretRow, int]] = {}
        for name in ("wyze", "garmin"):
            row = store.get_secret(name)
            if row:
                plaintext = crypto.decrypt(old_key, name, row.nonce, row.ciphertext)
                nonce, ct = crypto.encrypt(new_key, name, plaintext)
                rows[name] = (SecretRow(nonce, ct, row.key_version + 1), row.key_version)
        if rows:
            store.replace_secrets(rows)
    finally:
        try:  # best effort: the rotation has committed by now and must be reported
            store.release_lease(holder)
        except WiseLinkError as e:
            log.warning("could not release the rotation lease (%s); it expires on its own", e.category)
        finally:
            store.close()
    print(f"Re-encrypted {len(rows)} secret(s). Update WISELINK_ENCRYPTION_KEY everywhere now.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wiselink", description=DISCLAIMER)
    p.add_argument("--version", action="version", version=f"wiselink {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sync", help="run one sync (what the schedule runs)")
    s.add_argument("--dry-run", action="store_true", help="fetch and plan only; no writes")
    s.set_defaults(func=cmd_sync)
    a = sub.add_parser("auth", help="one-time interactive login (run locally)")
    asub = a.add_subparsers(dest="service", required=True)
    asub.add_parser("wyze").set_defaults(func=cmd_auth_wyze)
    asub.add_parser("garmin").set_defaults(func=cmd_auth_garmin)
    i = sub.add_parser("inspect", help="show raw Wyze fields to confirm units (local only)")
    i.add_argument("--days", type=int, default=14)
    i.set_defaults(func=cmd_inspect)
    sub.add_parser("status", help="recent runs and ledger counts").set_defaults(func=cmd_status)
    sub.add_parser("keygen", help="print a new encryption key").set_defaults(func=cmd_keygen)
    p_rt = sub.add_parser("relay-token", help="create the phone relay token and pairing code (run locally)")
    p_rt.add_argument("--url", help="ingest function URL (default: derived from DATABASE_URL)")
    p_rt.set_defaults(func=cmd_relay_token)
    sub.add_parser("rotate-key", help="re-encrypt secrets with WISELINK_NEW_ENCRYPTION_KEY").set_defaults(
        func=cmd_rotate_key
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as e:
        wlog.setup("INFO")
        log.error("configuration error: %s", e)
        return 2
    wlog.setup(settings.log_level)
    try:
        return int(args.func(settings, args))
    except WiseLinkError as e:
        log.error("%s: %s", e.category, e)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
