"""Configuration from environment variables (SPEC section 9, NFR-4)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError

MASS_UNITS = ("lb", "kg")
SOURCES = ("relay", "wyze")
SYNC_ROLE = "wiselink_sync"


def _int(env: dict[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise ConfigError(f"{name} must be an integer") from e
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value


def _opt(env: dict[str, str], name: str) -> str | None:
    value = env.get(name, "").strip()
    return value or None


@dataclass(frozen=True)
class Settings:
    source: str
    relay_stale_hours: int
    database_url: str | None
    database_ssl_root_cert: str | None
    encryption_key: str | None
    timezone: ZoneInfo
    lookback_hours: int
    backfill_days: int
    max_uploads_per_run: int
    wyze_mass_unit: str
    wyze_scale_model: str | None
    wyze_family_member_id: str | None
    alert_webhook_url: str | None
    healthcheck_url: str | None
    log_level: str
    run_url: str | None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        tz_name = env.get("TIMEZONE", "").strip() or "America/Detroit"
        try:
            tz = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ConfigError("TIMEZONE must be an IANA timezone name") from e
        unit = (env.get("WYZE_MASS_UNIT", "").strip() or "kg").lower()
        if unit == "lb":
            # Older releases read the SDK's pounds property; the adapter now reads raw kg
            # (ADR-0006), so a leftover "lb" would understate every weight.
            raise ConfigError("WYZE_MASS_UNIT=lb is no longer supported: Wyze records are read in kg. Remove it.")
        if unit not in MASS_UNITS:
            raise ConfigError("WYZE_MASS_UNIT must be 'kg'")
        level = (env.get("LOG_LEVEL", "").strip() or "INFO").upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ConfigError("LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
        for name in ("ALERT_WEBHOOK_URL", "HEALTHCHECK_URL"):
            url = _opt(env, name)
            if url and not url.startswith("https://"):
                raise ConfigError(f"{name} must be an https:// URL")
        run_url = None
        if env.get("GITHUB_SERVER_URL") and env.get("GITHUB_REPOSITORY") and env.get("GITHUB_RUN_ID"):
            run_url = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}"
        source = (env.get("WISELINK_SOURCE", "").strip() or "relay").lower()
        if source not in SOURCES:
            raise ConfigError("WISELINK_SOURCE must be 'relay' or 'wyze'")
        return cls(
            source=source,
            relay_stale_hours=_int(env, "RELAY_STALE_HOURS", 26, 1, 720),
            database_url=_opt(env, "DATABASE_URL"),
            database_ssl_root_cert=_root_cert(env),
            encryption_key=_opt(env, "WISELINK_ENCRYPTION_KEY"),
            timezone=tz,
            lookback_hours=_int(env, "LOOKBACK_HOURS", 72, 1, 720),
            backfill_days=_int(env, "BACKFILL_DAYS", 2, 0, 365),
            max_uploads_per_run=_int(env, "MAX_UPLOADS_PER_RUN", 50, 1, 500),
            wyze_mass_unit=unit,
            wyze_scale_model=_opt(env, "WYZE_SCALE_MODEL"),
            wyze_family_member_id=_opt(env, "WYZE_FAMILY_MEMBER_ID"),
            alert_webhook_url=_opt(env, "ALERT_WEBHOOK_URL"),
            healthcheck_url=_opt(env, "HEALTHCHECK_URL"),
            log_level=level,
            run_url=run_url,
        )

    def check_database_user(self) -> None:
        """Only run as the least-privilege role (ADR-0002). An allowlist, not a
        denylist: any other user (owner, service, or custom) is refused. Parsed
        with the driver's own parser so any password it accepts is accepted."""
        if not self.database_url:
            return
        from psycopg.conninfo import conninfo_to_dict

        try:
            user = str(conninfo_to_dict(self.database_url).get("user") or "")
        except Exception as e:
            raise ConfigError("DATABASE_URL could not be parsed") from e
        if user.split(".", 1)[0] != SYNC_ROLE:
            raise ConfigError(
                f"DATABASE_URL must log in as {SYNC_ROLE}.<project-ref> (README step 2); "
                "owner and service roles are refused"
            )

    def require_runtime(self) -> None:
        """Check the values a sync run cannot work without."""
        missing = [
            name
            for name, value in (
                ("DATABASE_URL", self.database_url),
                ("WISELINK_ENCRYPTION_KEY", self.encryption_key),
            )
            if not value
        ]
        if missing:
            raise ConfigError("missing required settings: " + ", ".join(missing))
        self.check_database_user()


def _root_cert(env: dict[str, str]) -> str | None:
    """PEM text of the database server's CA (Supabase: Database settings, SSL
    configuration). When set, connections use sslmode=verify-full (audit A1-4)."""
    pem = (env.get("DATABASE_SSL_ROOT_CERT") or "").strip().replace("\\n", "\n")
    if not pem:
        return None
    if not pem.startswith("-----BEGIN CERTIFICATE-----") or "-----END CERTIFICATE-----" not in pem:
        raise ConfigError("DATABASE_SSL_ROOT_CERT must be a PEM certificate (-----BEGIN CERTIFICATE----- ...)")
    return pem + "\n"
