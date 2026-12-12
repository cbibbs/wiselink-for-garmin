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
    assert (s.lookback_hours, s.backfill_days, s.max_uploads_per_run, s.wyze_mass_unit) == (72, 2, 50, "lb")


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
