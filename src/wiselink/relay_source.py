"""Health Connect phone relay source (ADR-0008, SPEC 4.1b, FR-14..16).

Reads weigh-ins the Android relay posted into ``wiselink.inbox`` and shapes
them like Wyze records so the shared mapping (SPEC 4.2) applies unchanged.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from .errors import RelayNotConfiguredError, RelayStaleError

log = logging.getLogger(__name__)
INBOX_RETENTION_DAYS = 31  # longer than the maximum LOOKBACK_HOURS (720)
INBOX_HARD_RETENTION_DAYS = 400  # longer than the maximum BACKFILL_DAYS (365)
TOKEN_BYTES = 32


class RelayStore(Protocol):
    def inbox_rows(self, start: datetime, end: datetime) -> list[dict[str, Any]]: ...
    def relay_status(self) -> dict[str, Any] | None: ...
    def set_relay_token_hash(self, sha256_hex: str) -> None: ...
    def prune_inbox(self, before: datetime) -> int: ...


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def inbox_to_record(row: dict[str, Any]) -> dict[str, Any]:
    """Shape an inbox row like a Wyze ScaleRecord (mass in kg)."""
    measured: datetime = row["measured_at"]
    weight = _f(row["weight_kg"])
    water_kg = _f(row.get("body_water_kg"))
    water_pct = water_kg / weight * 100 if water_kg and weight else None
    return {
        "key": f"hc:{row['source_id']}",
        "id": row["source_id"],
        "measure_ts": int(measured.timestamp() * 1000),
        "weight": weight,
        "body_fat": _f(row.get("body_fat_pct")),
        "body_water": water_pct,
        "bone_mineral": _f(row.get("bone_kg")),
        "bmr": _f(row.get("bmr_kcal_day")),
        # Lean body mass is not muscle mass; never sent as muscle (ADR-0008).
    }


class RelaySource:
    def __init__(self, store: RelayStore, *, stale_hours: int, clock=lambda: datetime.now(UTC)) -> None:
        self._store = store
        self._stale = timedelta(hours=stale_hours)
        self._clock = clock

    def ensure_session(self) -> None:
        status = self._store.relay_status()
        if status is None:
            raise RelayNotConfiguredError("no relay token; run `wiselink relay-token` and set up the phone app")
        seen = status.get("last_seen_at")
        if seen is None:
            raise RelayStaleError("the phone relay has never checked in")
        age = self._clock() - seen
        if age > self._stale:
            raise RelayStaleError(f"the phone relay last checked in {int(age.total_seconds() // 3600)} h ago")

    def fetch(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [inbox_to_record(r) for r in self._store.inbox_rows(start, end)]

    def prune(self) -> int:
        """Retention, run only after a successful live sync: rows the ledger
        has finished with go after INBOX_RETENTION_DAYS, anything else only
        once it is older than any backfill can reach (audit A2-4)."""
        now = self._clock()
        removed = self._store.prune_inbox(
            now - timedelta(days=INBOX_RETENTION_DAYS), now - timedelta(days=INBOX_HARD_RETENTION_DAYS)
        )
        if removed:
            log.info("pruned %d old inbox row(s)", removed)
        return removed


def new_relay_token() -> tuple[str, str]:
    """Return (token, sha256 hex). Only the hash is stored."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    return token, hashlib.sha256(token.encode("ascii")).hexdigest()
