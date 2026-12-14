"""Garmin destination: token restore/refresh, weigh-in listing, FIT upload
(SPEC 4.2, 5, 6). Scheduled runs never log in with a password (FR-8)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .errors import GarminAuthError, GarminQueryError, GarminUploadError
from .log import register_secret
from .mapping import WeighIn
from .store import SecretBox

log = logging.getLogger(__name__)

ROW_NAME = "garmin"
MATCH_SECONDS = 60
MATCH_KG = 0.05


@dataclass(frozen=True)
class GarminWeight:
    instant: datetime
    weight_kg: float


def _default_factory() -> Any:
    from garminconnect import Garmin

    return Garmin()


def _register(tokens_json: str) -> None:
    try:
        data = json.loads(tokens_json)
    except ValueError:
        return
    for v in data.values():
        if isinstance(v, str):
            register_secret(v)


def reusable_garmin_tokens(tokens_json: str | None) -> bool:
    """True when a ``client.dumps()`` bundle can restore and refresh a session
    with no password: it must hold the DI access and refresh tokens."""
    try:
        data = json.loads(tokens_json or "")
    except ValueError:
        return False
    return isinstance(data, dict) and bool(data.get("di_token")) and bool(data.get("di_refresh_token"))


class GarminSink:
    def __init__(self, box: SecretBox, *, factory: Callable[[], Any] = _default_factory) -> None:
        self._box = box
        self._factory = factory
        self._api: Any = None
        self._tokens_at_load: str | None = None

    def connect(self) -> None:
        bundle = self._box.load(ROW_NAME)
        tokens = (bundle or {}).get("tokens")
        if not tokens:
            raise GarminAuthError("no Garmin session stored; run `wiselink auth garmin` locally")
        _register(tokens)
        api = self._factory()
        try:
            # A JSON string is treated as inline token data, never a path.
            api.login(tokenstore=tokens)
        except Exception as e:
            raise GarminAuthError("Garmin session could not be restored; run `wiselink auth garmin` locally") from e
        self._api = api
        self._tokens_at_load = tokens
        self.persist_tokens()

    def persist_tokens(self) -> None:
        """FR-9: store tokens again if garminconnect rotated them."""
        if self._api is None:
            return
        current = self._api.client.dumps()
        if current and current != self._tokens_at_load:
            _register(current)
            self._box.save(ROW_NAME, {"tokens": current})
            self._tokens_at_load = current
            log.info("Garmin session refreshed and stored")

    def existing_weights(self, start: date, end: date) -> list[GarminWeight]:
        """Weigh-ins Garmin already has between two local dates (inclusive)."""
        try:
            data = self._api.get_weigh_ins(start.isoformat(), end.isoformat())
        except Exception as e:
            raise GarminQueryError(f"Garmin weigh-in query failed ({type(e).__name__})") from e
        return parse_weigh_ins(data)

    def upload(self, w: WeighIn, tz: ZoneInfo) -> None:
        try:
            resp = self._api.add_body_composition(**w.garmin_kwargs(tz))
        except Exception as e:
            raise GarminUploadError(f"Garmin upload failed ({type(e).__name__})") from e
        failures = _import_failures(resp)
        if failures:
            raise GarminUploadError(f"Garmin reported {failures} import failure(s)")
        self.persist_tokens()


def _import_failures(resp: Any) -> int:
    if not isinstance(resp, dict):
        return 0
    result = resp.get("detailedImportResult")
    if isinstance(result, dict):
        failures = result.get("failures")
        if isinstance(failures, list):
            return len(failures)
    return 0


def parse_weigh_ins(data: Any) -> list[GarminWeight]:
    """Parse ``get_weigh_ins`` output defensively. Garmin reports weight in
    grams and ``timestampGMT`` / ``date`` in epoch milliseconds."""
    out: list[GarminWeight] = []
    if not isinstance(data, dict):
        return out
    entries: list[dict] = []
    for day in data.get("dailyWeightSummaries") or []:
        if isinstance(day, dict):
            entries.extend(m for m in day.get("allWeightMetrics") or [] if isinstance(m, dict))
    entries.extend(m for m in data.get("dateWeightList") or [] if isinstance(m, dict))
    for m in entries:
        ts = m.get("timestampGMT") or m.get("date")
        grams = m.get("weight")
        if not isinstance(ts, (int, float)) or not isinstance(grams, (int, float)):
            continue
        out.append(GarminWeight(datetime.fromtimestamp(ts / 1000, tz=UTC), grams / 1000.0))
    return out


def matches(w: WeighIn, existing: list[GarminWeight]) -> bool:
    for g in existing:
        if (
            abs((g.instant - w.measured_at).total_seconds()) <= MATCH_SECONDS
            and abs(g.weight_kg - w.weight_kg) <= MATCH_KG
        ):
            return True
    return False


def local_date_range(weighins: list[WeighIn], tz: ZoneInfo) -> tuple[date, date]:
    days = [w.local_time(tz).date() for w in weighins]
    # Pad a day each side: Garmin may bucket by its own profile timezone.
    return min(days) - timedelta(days=1), max(days) + timedelta(days=1)
