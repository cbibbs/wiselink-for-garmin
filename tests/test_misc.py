"""Config, logging redaction (AC-4), and alert content."""

import logging

import pytest

from wiselink import log as wlog
from wiselink.alerts import message
from wiselink.config import Settings
from wiselink.errors import ConfigError
from wiselink.store import RunCounts


def test_defaults():
    s = Settings.from_env({})
    assert s.timezone.key == "America/Detroit"
    assert (s.lookback_hours, s.backfill_days, s.max_uploads_per_run, s.wyze_mass_unit) == (72, 2, 50, "kg")


@pytest.mark.parametrize(
    "env",
    [
        {"TIMEZONE": "Mars/Base"},
        {"LOOKBACK_HOURS": "0"},
        {"BACKFILL_DAYS": "x"},
        {"WYZE_MASS_UNIT": "stone"},
        {"ALERT_WEBHOOK_URL": "http://insecure.example"},
        {"LOG_LEVEL": "TRACE"},
    ],
)
def test_invalid_config(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_require_runtime():
    with pytest.raises(ConfigError):
        Settings.from_env({}).require_runtime()


def test_redaction_of_registered_and_shaped_secrets(caplog):
    wlog.register_secret("supersecretvalue123")
    f = wlog.RedactingFilter()
    rec = logging.LogRecord(
        "x",
        logging.INFO,
        "",
        0,
        "tok=%s url=%s auth=%s jwt=%s",
        (
            "supersecretvalue123",
            "postgresql://wiselink_sync.abc:hunter2pass@host:5432/postgres",
            "Bearer abcdefghijklmnop",
            "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4",
        ),
        None,
    )
    f.filter(rec)
    msg = rec.getMessage()
    for leaked in ("supersecretvalue123", "hunter2pass", "abcdefghijklmnop", "SflKxwRJSMeKKF2QT4"):
        assert leaked not in msg
    assert "[REDACTED]" in msg


def test_tracebacks_reduced_to_type():
    f = wlog.RedactingFilter()
    try:
        raise ValueError("body: {refresh_token: zzz}")
    except ValueError:
        import sys

        rec = logging.LogRecord("x", logging.ERROR, "", 0, "failed", None, sys.exc_info())
    f.filter(rec)
    assert rec.exc_info is None and "zzz" not in rec.getMessage() and "ValueError" in rec.getMessage()


def test_third_party_loggers_capped():
    wlog.setup("DEBUG")
    for name in wlog.THIRD_PARTY_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING


def test_alert_message_has_no_sensitive_fields():
    text = message("failed", "garmin_auth_expired", RunCounts(1, 0, 0, 0), "https://github.com/o/r/actions/runs/1")
    assert "garmin_auth_expired" in text and "fetched=1" in text
    assert "kg" not in text and "@" not in text


@pytest.mark.parametrize(
    "user", ["postgres.abcdef", "postgres", "service_role", "supabase_storage_admin", "dashboard_user", "wiselink"]
)
def test_refuses_privileged_database_user(user):
    s = Settings.from_env(
        {"DATABASE_URL": f"postgresql://{user}:pw@host:5432/postgres", "WISELINK_ENCRYPTION_KEY": "x"}
    )
    with pytest.raises(ConfigError, match="wiselink_sync"):
        s.require_runtime()


def test_accepts_wiselink_sync_user():
    Settings.from_env(
        {"DATABASE_URL": "postgresql://wiselink_sync.abcdef:pw@host:5432/postgres", "WISELINK_ENCRYPTION_KEY": "x"}
    ).require_runtime()


def test_connect_hint_never_echoes_driver_text():
    from wiselink.store import connect_hint

    e = Exception('FATAL: password authentication failed for user "wiselink_sync.secretref" at 10.1.2.3')
    hint = connect_hint(e)
    assert "password rejected" in hint and "secretref" not in hint and "10.1.2.3" not in hint
    assert connect_hint(Exception("weird")) == "Exception; check DATABASE_URL"


def test_bracket_in_password_is_accepted():
    Settings.from_env(
        {
            "DATABASE_URL": "postgresql://wiselink_sync.abcdef:ex[42-secret@host:5432/postgres?sslmode=require",
            "WISELINK_ENCRYPTION_KEY": "x",
        }
    ).require_runtime()


def test_missing_user_refused():
    s = Settings.from_env({"DATABASE_URL": "postgresql://host:5432/postgres", "WISELINK_ENCRYPTION_KEY": "x"})
    with pytest.raises(ConfigError):
        s.require_runtime()


def test_wyze_login_reason_from_http_error():
    import requests

    from wiselink.cli import wyze_login_reason

    resp = requests.Response()
    resp.status_code = 400
    resp._content = b'{"errorCode": 1000, "description": "UserNameOrPasswordError", "access_token": "zzz"}'
    reason = wyze_login_reason(requests.HTTPError("400", response=resp))
    assert "HTTP 400" in reason and "1000" in reason and "UserNameOrPasswordError" in reason
    assert "Google" in reason and "zzz" not in reason


def _http_error(status, body):
    import requests

    resp = requests.Response()
    resp.status_code = status
    resp._content = body
    return requests.HTTPError(str(status), response=resp)


def test_wyze_rate_limit_is_not_password_advice():
    from wiselink.cli import wyze_login_category, wyze_login_reason

    e = _http_error(429, b"{}")
    assert "wait at least 30 minutes" in wyze_login_reason(e)
    assert wyze_login_category(e) == "wyze_rate_limited"


def test_wyze_too_many_attempts_code_1000():
    from wiselink.cli import wyze_login_category, wyze_login_reason

    class E(Exception):
        response = {"code": 1000, "msg": "Too many failed attempts"}

    reason = wyze_login_reason(E())
    assert "wait" in reason and "Google" not in reason
    assert wyze_login_category(E()) == "wyze_rate_limited"


def test_blank_prompt_keeps_field_error(monkeypatch):
    from wiselink import cli

    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr(cli, "_open", lambda s: (type("S", (), {"close": lambda self: None})(), None))
    monkeypatch.setattr(cli, "_in_ci", lambda: False)
    with pytest.raises(ConfigError, match="Wyze email is required"):
        cli.cmd_auth_wyze(Settings.from_env({}), None)


def test_wyze_account_locked_is_not_cooldown():
    from wiselink.cli import wyze_login_category, wyze_login_reason

    class E(Exception):
        response = {"code": 1003, "msg": "UserIsLocked"}

    reason = wyze_login_reason(E())
    assert "locked" in reason and "30 minutes" not in reason
    assert wyze_login_category(E()) == "wyze_login_failed"


def test_legacy_lb_setting_is_refused():
    """Devin review of #5: an upgraded install with WYZE_MASS_UNIT=lb must not upload kg as lb."""
    import pytest

    from wiselink.errors import ConfigError

    with pytest.raises(ConfigError, match="no longer supported"):
        Settings.from_env({"WYZE_MASS_UNIT": "lb"})


def test_database_root_cert_setting():
    import pytest

    from wiselink.errors import ConfigError

    assert Settings.from_env({}).database_ssl_root_cert is None
    pem = "-----BEGIN CERTIFICATE-----\\nMIIB\\n-----END CERTIFICATE-----"
    got = Settings.from_env({"DATABASE_SSL_ROOT_CERT": pem}).database_ssl_root_cert
    assert got.startswith("-----BEGIN CERTIFICATE-----\nMIIB\n") and got.endswith("\n")
    with pytest.raises(ConfigError):
        Settings.from_env({"DATABASE_SSL_ROOT_CERT": "not a cert"})


def test_remote_database_requires_root_cert():
    from wiselink.errors import ConfigError
    from wiselink.store import PostgresStore, _is_local

    assert _is_local("postgresql://u:p@localhost:5432/db")
    assert _is_local("host=/tmp port=5432")
    assert not _is_local("postgresql://u:p@aws-0-us-east-2.pooler.supabase.com:5432/postgres")
    assert not _is_local("dbname=postgres")  # host would come from PGHOST or a default
    assert not _is_local("host=localhost hostaddr=203.0.113.5")

    with pytest.raises(ConfigError, match="DATABASE_SSL_ROOT_CERT"):
        PostgresStore("postgresql://u:p@db.example.invalid:5432/postgres")


def test_is_local_environment(monkeypatch):
    from wiselink.store import _is_local

    monkeypatch.setenv("PGHOST", "db.example.com")
    assert _is_local("postgresql://u@localhost/db")  # the DSN's host wins over PGHOST
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.5")
    assert not _is_local("postgresql://u@localhost/db")  # but PGHOSTADDR picks the address
