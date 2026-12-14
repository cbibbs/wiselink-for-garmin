"""Failure notification (ADR-0005, SPEC section 7).

Messages contain only the outcome, a fixed error category, counts, and the
workflow run URL. Never tokens, emails, API bodies, or health values."""

from __future__ import annotations

import json
import logging
import urllib.request

from .config import Settings
from .store import RunCounts

log = logging.getLogger(__name__)
TIMEOUT = 10


def _send(url: str, data: bytes | None = None) -> None:
    if not url.startswith("https://"):  # enforced in config as well
        raise ValueError("alert URLs must be https")
    req = urllib.request.Request(  # noqa: S310 - scheme checked above
        url,
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json", "User-Agent": "wiselink-for-garmin"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310  # nosec B310 - https only
        resp.read(256)


def message(outcome: str, category: str | None, counts: RunCounts, run_url: str | None) -> str:
    parts = [f"WiseLink for Garmin: run {outcome}"]
    if category:
        parts.append(f"error={category}")
    parts.append(
        f"fetched={counts.fetched} uploaded={counts.uploaded} reconciled={counts.reconciled} rejected={counts.rejected}"
    )
    if run_url:
        parts.append(run_url)
    return " | ".join(parts)


def notify(settings: Settings, outcome: str, category: str | None, counts: RunCounts) -> None:
    text = message(outcome, category, counts, settings.run_url)
    if settings.healthcheck_url and outcome != "skipped":
        url = settings.healthcheck_url.rstrip("/") + ("/fail" if outcome == "failed" else "")
        try:
            _send(url, text.encode() if outcome == "failed" else None)
        except Exception as e:
            log.warning("healthcheck ping failed (%s)", type(e).__name__)
    if settings.alert_webhook_url and outcome == "failed":
        try:
            _send(settings.alert_webhook_url, json.dumps({"text": text}).encode())
        except Exception as e:
            log.warning("alert webhook failed (%s)", type(e).__name__)
