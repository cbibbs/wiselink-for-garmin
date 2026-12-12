"""One sync run (SPEC sections 2 and 5)."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from .config import Settings
from .errors import WiseLinkError
from .garmin_sink import GarminWeight, local_date_range, matches
from .mapping import Rejected, WeighIn, map_record
from .store import RunCounts, Store

log = logging.getLogger(__name__)
UPLOAD_SPACING_SECONDS = 1.0
MAX_CATCHUP = timedelta(days=30)  # how far back a run catches up after failures


class Source(Protocol):
    def ensure_session(self) -> None: ...
    def fetch(self, start: datetime, end: datetime) -> list[Any]: ...


class Sink(Protocol):
    def connect(self) -> None: ...
    def existing_weights(self, start: Any, end: Any) -> list[GarminWeight]: ...
    def upload(self, w: WeighIn, tz: ZoneInfo) -> None: ...
    def persist_tokens(self) -> None: ...


@dataclass
class RunResult:
    outcome: str  # ok | failed | skipped
    category: str | None = None
    counts: RunCounts = field(default_factory=RunCounts)
    planned: list[WeighIn] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if self.outcome == "failed" else 0


def _minute(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")


def run_sync(
    settings: Settings,
    store: Store,
    source: Source,
    sink: Sink,
    *,
    now: datetime,
    dry_run: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    mass_unit: str | None = None,
) -> RunResult:
    tz = settings.timezone
    holder = uuid.uuid4().hex
    if not dry_run and not store.acquire_lease(holder):
        log.info("another run holds the lease; exiting")
        return RunResult("skipped")

    result = RunResult("ok")
    counts = result.counts
    run_id = None if dry_run else store.run_start()
    try:
        # The window reaches back to the last complete run, so failed or capped
        # runs never leave weigh-ins behind (bounded by MAX_CATCHUP).
        lookback = timedelta(hours=settings.lookback_hours)
        last_complete = store.last_complete_run_started_at()
        first_run = last_complete is None
        if first_run:
            # Anchor the backfill on the first run ever, so capped or failed first
            # runs never move the lower bound forward past unsent weigh-ins.
            backfill = timedelta(days=settings.backfill_days) if settings.backfill_days else timedelta(hours=1)
            anchor = min(store.first_run_started_at() or now, now)
            start = max(anchor - backfill, now - max(backfill, MAX_CATCHUP))
        else:
            start = max(min(now - lookback, last_complete - lookback), now - MAX_CATCHUP)
        log.info("window %s .. %s (first_run=%s)", _minute(start, tz), _minute(now, tz), first_run)

        source.ensure_session()
        sink.connect()  # every run, so dead Garmin tokens alert before a weigh-in is missed
        records = source.fetch(start, now)
        counts.fetched = len(records)

        mapped: dict[str, WeighIn | Rejected] = {}
        for r in records:
            m = map_record(r, mass_unit or settings.wyze_mass_unit)
            mapped.setdefault(m.key, m)

        weighins = [m for m in mapped.values() if isinstance(m, WeighIn)]
        rejects = [m for m in mapped.values() if isinstance(m, Rejected)]
        known = store.ledger_rows(list(mapped.keys()), [m.measured_at for m in mapped.values() if m.measured_at])
        by_key = {row.key: row for row in known}
        by_instant = {row.measured_at: row for row in known}

        new_rejections = 0
        for rj in rejects:
            if rj.key in by_key:
                continue
            new_rejections += 1
            counts.rejected += 1
            log.warning(
                "rejected record at %s: %s",
                _minute(rj.measured_at, tz) if rj.measured_at else "unknown time",
                rj.reason,
            )
            if rj.measured_at and not dry_run and rj.measured_at not in by_instant:
                store.ledger_insert_rejected(rj.key, rj.measured_at, rj.reason)

        capped = False
        todo: list[WeighIn] = []
        seen_instants: set[datetime] = set()
        for w in sorted(weighins, key=lambda x: x.measured_at):
            row = by_key.get(w.key) or by_instant.get(w.measured_at)
            if row is not None and (row.status != "pending" or row.key != w.key):
                continue
            if w.measured_at in seen_instants:
                continue
            seen_instants.add(w.measured_at)
            todo.append(w)

        if len(todo) > settings.max_uploads_per_run:
            log.info(
                "capping uploads at %d of %d; the rest follow next run",
                settings.max_uploads_per_run,
                len(todo),
            )
            todo = todo[: settings.max_uploads_per_run]
            capped = True

        if todo:
            existing = sink.existing_weights(*local_date_range(todo, tz))
            for i, w in enumerate(todo):
                if dry_run:
                    result.planned.append(w)
                    log.info(
                        "would %s weigh-in at %s (%d composition fields)",
                        "skip (already in Garmin)" if matches(w, existing) else "upload",
                        _minute(w.measured_at, tz),
                        len(w.composition),
                    )
                    continue
                store.ledger_insert_pending(w.key, w.measured_at, w.weight_kg)
                if matches(w, existing):
                    store.ledger_set(w.key, "synced", "reconciled")
                    counts.reconciled += 1
                    log.info("weigh-in at %s already in Garmin; marked synced", _minute(w.measured_at, tz))
                    continue
                if i:
                    sleep(UPLOAD_SPACING_SECONDS)
                try:
                    sink.upload(w, tz)
                except WiseLinkError:
                    store.ledger_bump_attempts(w.key)
                    raise
                store.ledger_set(w.key, "synced")
                counts.uploaded += 1
                log.info(
                    "uploaded weigh-in at %s (%d composition fields, %d dropped)",
                    _minute(w.measured_at, tz),
                    len(w.composition),
                    len(w.dropped_fields),
                )
        sink.persist_tokens()
        if new_rejections:
            result.outcome, result.category = "failed", "record_rejected"
        elif capped:
            result.category = "capped"  # still ok; the next run widens its window to finish
    except WiseLinkError as e:
        result.outcome, result.category = "failed", e.category
        log.error("run failed: %s", e.category)
    except Exception as e:  # never let an unexpected error pass silently
        result.outcome, result.category = "failed", "internal_error"
        log.error("run failed: internal_error (%s)", type(e).__name__)
    finally:
        if not dry_run:
            try:
                if run_id is not None:
                    store.run_finish(run_id, result.outcome, result.category, counts)
            except Exception as e:
                result.outcome, result.category = "failed", result.category or "ledger_error"
                log.error("could not record run outcome (%s)", type(e).__name__)
            try:
                store.release_lease(holder)
            except Exception as e:
                log.warning("could not release lease (%s); it expires on its own", type(e).__name__)
    log.info(
        "run %s: fetched=%d uploaded=%d reconciled=%d rejected=%d",
        result.outcome,
        counts.fetched,
        counts.uploaded,
        counts.reconciled,
        counts.rejected,
    )
    return result
