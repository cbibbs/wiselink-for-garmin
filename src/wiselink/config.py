"""Configuration from environment variables (SPEC section 9, NFR-4)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError

MASS_UNITS = ("lb", "kg")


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
    database_url: str | None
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
        unit = (env.get("WYZE_MASS_UNIT", "").strip() or "lb").lower()
        if unit not in MASS_UNITS:
            raise ConfigError("WYZE_MASS_UNIT must be 'lb' or 'kg'")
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
        return cls(
            database_url=_opt(env, "DATABASE_URL"),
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
        """Refuse to run as an owner or service role (ADR-0002)."""
        from urllib.parse import urlsplit

        if not self.database_url:
            return
        try:
            user = (urlsplit(self.database_url).username or "").split(".", 1)[0]
        except ValueError as e:
            raise ConfigError("DATABASE_URL is not a valid URL") from e
        if user in ("postgres", "supabase_admin", "service_role", "authenticator"):
            raise ConfigError(
                f"DATABASE_URL logs in as '{user}'; use the least-privilege role "
                "wiselink_sync.<project-ref> instead (README step 2)"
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
