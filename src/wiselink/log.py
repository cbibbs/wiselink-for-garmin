"""Logging setup with secret redaction (SPEC section 8, AC-4).

Workflow logs of a public repository are public. The rules:
- WiseLink's own log lines carry counts, statuses, and minute-rounded times.
- Every registered secret value is replaced with ``[REDACTED]`` in any record,
  including records from third-party libraries.
- Third-party loggers are capped at WARNING so request/response debug output
  from the API libraries never reaches the log.
"""

from __future__ import annotations

import logging
import re
import threading

_REDACTED = "[REDACTED]"
_lock = threading.Lock()
_secrets: set[str] = set()

# Shapes that are always scrubbed even if not registered: bearer tokens, JWTs,
# and URL credentials.
_PATTERNS = [
    re.compile(r"(?i)bearer\s+[a-z0-9._~+/=-]{8,}"),
    re.compile(r"eyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}"),
    re.compile(r"(?i)(postgres(?:ql)?://[^:/\s]+:)[^@\s]+@"),
]

THIRD_PARTY_LOGGERS = ("wyze_sdk", "garminconnect", "urllib3", "requests", "curl_cffi", "psycopg")


def register_secret(value: str | None) -> None:
    """Register a value that must never appear in logs. Short values are
    ignored to avoid redacting ordinary words."""
    if value and len(value) >= 8:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for s in secrets:
        if s in text:
            text = text.replace(s, _REDACTED)
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + _REDACTED + "@", text)
        else:
            text = pattern.sub(_REDACTED, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None
        if record.exc_info:
            # Tracebacks can include API bodies; keep only the exception type.
            exc_type = record.exc_info[0]
            record.msg += f" ({exc_type.__name__ if exc_type else 'error'})"
            record.exc_info = None
            record.exc_text = None
        return True


def setup(level: str = "INFO") -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    root.setLevel(level)
    for name in THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
