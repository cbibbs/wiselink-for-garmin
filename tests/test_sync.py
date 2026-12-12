from datetime import UTC, datetime, timedelta

import pytest
from conftest import NOW, MemoryStore, Rec, ms

from wiselink.config import Settings
from wiselink.errors import GarminAuthError, GarminUploadError, WyzeAuthError
from wiselink.garmin_sink import GarminWeight
from wiselink.sync import run_sync


class FakeSource:
    def __init__(self, records=None, auth_error=False):
        self.records = records or []
        self.auth_error = auth_error
        self.windows = []

    def ensure_session(self):
        if self.auth_error:
            raise WyzeAuthError("expired")

    def fetch(self, start, end):
        self.windows.append((start, end))
        return [r for r in self.records if r.measure_ts is None or ms(start) <= r.measure_ts <= ms(end)]


class FakeSink:
    def __init__(self, existing=None, fail_upload=False, auth_error=False):
        self.uploads = []
        self.existing = existing or []
        self.fail_upload = fail_upload
        self.auth_error = auth_error
        self.persisted = 0

    def connect(self):
        if self.auth_error:
            raise GarminAuthError("expired")

    def existing_weights(self, start, end):
        return list(self.existing)

    def upload(self, w, tz):
        if self.fail_upload:
            raise GarminUploadError("boom")
        self.uploads.append(w)
        # Garmin now has it, as the real service would.
        self.existing.append(GarminWeight(w.measured_at, w.weight_kg))

    def persist_tokens(self):
        self.persisted += 1


def rec(i, minutes_ago, weight=180.0, **kw):
    return Rec(str(i), ms(NOW - timedelta(minutes=minutes_ago)), weight, **kw)


def run(settings, store, source, sink, **kw):
    return run_sync(settings, store, source, sink, now=NOW, sleep=lambda s: None, **kw)


def test_uploads_new_records_oldest_first(settings, store):
    src = FakeSource([rec(2, 10), rec(1, 30)])
    sink = FakeSink()
    r = run(settings, store, src, sink)
    assert r.outcome == "ok" and r.exit_code == 0
    assert [w.key for w in sink.uploads] == ["wyze:1", "wyze:2"]
    assert all(v["status"] == "synced" for v in store.ledger.values())
    assert r.counts.uploaded == 2


def test_rerun_creates_no_duplicates(settings, store):  # AC-3
    src = FakeSource([rec(1, 30)])
    sink = FakeSink()
    run(settings, store, src, sink)
    run(settings, store, src, sink)
    run(settings, store, src, sink)
    assert len(sink.uploads) == 1


def test_same_instant_different_id_is_one_weighin(settings, store):
    t = ms(NOW - timedelta(minutes=5))
    src = FakeSource([Rec("a", t, 180.0), Rec("b", t, 180.0)])
    sink = FakeSink()
    run(settings, store, src, sink)
    run(settings, store, src, sink)
    assert len(sink.uploads) == 1


def test_crash_after_upload_before_ledger_is_reconciled(settings, store):  # AC-3
    src = FakeSource([rec(1, 30)])
    sink = FakeSink()
    store.fail_on.add("ledger_set")
    r = run(settings, store, src, sink)
    assert r.outcome == "failed"
    assert store.ledger["wyze:1"]["status"] == "pending"
    store.fail_on.clear()
    r2 = run(settings, store, src, sink)
    assert r2.outcome == "ok"
    assert len(sink.uploads) == 1, "must not upload again"
    assert store.ledger["wyze:1"]["status"] == "synced"
    assert r2.counts.reconciled == 1


def test_weighin_already_in_garmin_is_not_uploaded(settings, store):
    r1 = rec(1, 30)
    instant = datetime.fromtimestamp(r1.measure_ts / 1000, tz=UTC) + timedelta(seconds=20)
    sink = FakeSink(existing=[GarminWeight(instant, 180.0)])
    run(settings, store, FakeSource([r1]), sink)
    assert sink.uploads == []
    assert store.ledger["wyze:1"]["status"] == "synced"


def test_upload_failure_fails_run_and_retries_next_time(settings, store):
    src = FakeSource([rec(1, 30)])
    bad = FakeSink(fail_upload=True)
    r = run(settings, store, src, bad)
    assert r.outcome == "failed" and r.category == "garmin_upload_failed" and r.exit_code == 1
    assert store.ledger["wyze:1"]["attempts"] == 1
    good = FakeSink()
    run(settings, store, src, good)
    assert len(good.uploads) == 1


@pytest.mark.parametrize(
    "src,sink,category",
    [
        (FakeSource(auth_error=True), FakeSink(), "wyze_auth_expired"),
        (FakeSource(), FakeSink(auth_error=True), "garmin_auth_expired"),
    ],
)
def test_auth_failure_exits_nonzero(settings, store, src, sink, category):  # AC-5
    r = run(settings, store, src, sink)
    assert r.exit_code == 1 and r.category == category
    assert store.runs[-1]["outcome"] == "failed"
    assert store.lease_holder is None


def test_garmin_checked_even_without_new_records(settings, store):
    r = run(settings, store, FakeSource([]), FakeSink(auth_error=True))
    assert r.exit_code == 1


def test_overlapping_run_is_skipped(settings, store):
    store.lease_holder = "someone-else"
    sink = FakeSink()
    r = run(settings, store, FakeSource([rec(1, 30)]), sink)
    assert r.outcome == "skipped" and r.exit_code == 0
    assert sink.uploads == []


def test_rejected_record_alerts_once(settings, store):
    src = FakeSource([rec(1, 30, weight=2000.0)])
    r1 = run(settings, store, src, FakeSink())
    assert r1.outcome == "failed" and r1.category == "record_rejected"
    assert store.ledger["wyze:1"]["status"] == "rejected"
    r2 = run(settings, store, src, FakeSink())
    assert r2.outcome == "ok"


def test_first_run_uses_backfill_then_lookback(store):
    s = Settings.from_env({"BACKFILL_DAYS": "10", "LOOKBACK_HOURS": "6"})
    src = FakeSource([])
    run(s, store, src, FakeSink())
    run(s, store, src, FakeSink())
    assert src.windows[0][0] == NOW - timedelta(days=10)
    assert src.windows[1][0] == NOW - timedelta(hours=6)


def test_capped_backfill_finishes_outside_lookback(store):
    """Devin audit 1: a capped first run must not strand older weigh-ins."""
    s = Settings.from_env({"MAX_UPLOADS_PER_RUN": "1", "BACKFILL_DAYS": "7", "LOOKBACK_HOURS": "72"})
    src = FakeSource([rec(i, 60 * 24 * d) for i, d in ((1, 4), (2, 5), (3, 6))])
    sink = FakeSink()

    def at(hours_later):
        store.clock = NOW + timedelta(hours=hours_later)
        return run_sync(s, store, src, sink, now=store.clock, sleep=lambda x: None)

    assert at(0).category == "capped"
    at(1)
    at(2)
    assert sorted(w.key for w in sink.uploads) == ["wyze:1", "wyze:2", "wyze:3"]


def test_capped_backfill_keeps_original_lower_bound(store):
    """Devin review of #5: a record near the original backfill edge must not age out."""
    s = Settings.from_env({"MAX_UPLOADS_PER_RUN": "1", "BACKFILL_DAYS": "1", "LOOKBACK_HOURS": "25"})
    src = FakeSource([rec(1, 60 * 24 - 1), rec(2, 60 * 24 - 6), rec(3, 10), rec(4, 5)])
    sink = FakeSink()
    for h in range(5):
        store.clock = NOW + timedelta(hours=h)
        run_sync(s, store, src, sink, now=store.clock, sleep=lambda x: None)
    assert sorted(w.key for w in sink.uploads) == ["wyze:1", "wyze:2", "wyze:3", "wyze:4"]


def test_window_catches_up_after_failures(store):
    s = Settings.from_env({"LOOKBACK_HOURS": "6"})
    src = FakeSource([])
    store.clock = NOW - timedelta(days=5)
    run_sync(s, store, src, FakeSink(), now=store.clock, sleep=lambda x: None)  # last good run
    store.clock = NOW - timedelta(days=4)
    run_sync(s, store, src, FakeSink(auth_error=True), now=store.clock, sleep=lambda x: None)
    store.clock = NOW
    run(s, store, src, FakeSink())
    assert src.windows[-1][0] == NOW - timedelta(days=5, hours=6)
    store.runs.clear()
    store.clock = NOW - timedelta(days=90)
    run_sync(s, store, src, FakeSink(), now=store.clock, sleep=lambda x: None)
    store.clock = NOW
    run(s, store, src, FakeSink())
    assert src.windows[-1][0] == NOW - timedelta(days=30)  # bounded catch-up


def test_upload_cap(store):
    s = Settings.from_env({"MAX_UPLOADS_PER_RUN": "2", "BACKFILL_DAYS": "1"})
    src = FakeSource([rec(i, 10 * i) for i in range(1, 6)])
    sink = FakeSink()
    run(s, store, src, sink)
    assert len(sink.uploads) == 2
    run(s, store, src, sink)
    run(s, store, src, sink)
    assert len(sink.uploads) == 5


def test_dry_run_writes_nothing(settings, store):
    sink = FakeSink()
    r = run(settings, store, FakeSource([rec(1, 30)]), sink, dry_run=True)
    assert sink.uploads == [] and store.ledger == {} and store.runs == []
    assert len(r.planned) == 1


def test_unexpected_error_is_loud(settings, store):
    class Boom(FakeSource):
        def fetch(self, start, end):
            raise RuntimeError("secret-looking text that must not be logged")

    r = run(settings, store, Boom(), FakeSink())
    assert r.exit_code == 1 and r.category == "internal_error"


def test_tokens_persisted_each_run(settings, store):
    sink = FakeSink()
    run(settings, store, FakeSource([rec(1, 30)]), sink)
    assert sink.persisted >= 1


def test_memory_store_is_a_store():
    from wiselink.store import Store

    s: Store = MemoryStore()  # type-level check that the fake matches the protocol
    assert s
