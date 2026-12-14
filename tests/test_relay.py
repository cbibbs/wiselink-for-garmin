"""Health Connect relay source (ADR-0008, FR-14..16)."""

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from conftest import NOW

from wiselink.config import Settings
from wiselink.errors import RelayNotConfiguredError, RelayStaleError
from wiselink.mapping import WeighIn, map_record
from wiselink.relay_source import RelaySource, inbox_to_record, new_relay_token


def row(i, minutes_ago, **kw):
    base = {
        "source_id": f"rec-{i}",
        "measured_at": NOW - timedelta(minutes=minutes_ago),
        "weight_kg": 81.65,
        "body_fat_pct": 22.5,
        "body_water_kg": 45.0,
        "bone_kg": 3.2,
        "bmr_kcal_day": 1800.0,
    }
    base.update(kw)
    return base


class FakeRelayStore:
    def __init__(self, rows=(), seen=NOW - timedelta(hours=1), configured=True):
        self.rows = list(rows)
        self.seen = seen
        self.configured = configured
        self.pruned_before = None
        self.hash = None

    def inbox_rows(self, start, end):
        return [r for r in self.rows if start <= r["measured_at"] <= end]

    def relay_status(self):
        if not self.configured:
            return None
        return {"created_at": NOW - timedelta(days=1), "last_seen_at": self.seen, "last_count": 0}

    def set_relay_token_hash(self, h):
        self.hash = h

    def prune_inbox(self, before, hard_before):
        self.pruned_before = (before, hard_before)
        return 0


def test_inbox_row_maps_to_garmin_fields():
    w = map_record(inbox_to_record(row(1, 30)), "kg")
    assert isinstance(w, WeighIn)
    assert w.key == "hc:rec-1"
    assert w.weight_kg == 81.65
    assert w.composition["percent_fat"] == 22.5
    assert w.composition["percent_hydration"] == round(45 / 81.65 * 100, 2)
    assert w.composition["bone_mass"] == 3.2
    assert w.composition["basal_met"] == 1800
    assert "muscle_mass" not in w.composition  # lean mass is never sent as muscle


def test_inbox_row_minimal():
    r = row(1, 5, body_fat_pct=None, body_water_kg=None, bone_kg=None, bmr_kcal_day=None)
    w = map_record(inbox_to_record(r), "kg")
    assert w.composition == {}


def test_inbox_timezone_instant_preserved():
    from zoneinfo import ZoneInfo

    r = row(1, 0, measured_at=datetime(2026, 12, 12, 4, 10, tzinfo=UTC))  # 23:10 EST Dec 11
    w = map_record(inbox_to_record(r), "kg")
    assert w.garmin_kwargs(ZoneInfo("America/Detroit"))["timestamp"] == "2026-12-11T23:10:00-05:00"


def test_relay_source_fetch_and_prune():
    store = FakeRelayStore([row(1, 30), row(2, 60 * 24 * 10)])
    src = RelaySource(store, stale_hours=26, clock=lambda: NOW)
    src.ensure_session()
    got = src.fetch(NOW - timedelta(hours=72), NOW)
    assert [g["key"] for g in got] == ["hc:rec-1"]
    assert store.pruned_before is None  # fetch is read-only (audit A2-4)
    src.prune()
    assert store.pruned_before == (NOW - timedelta(days=31), NOW - timedelta(days=400))


@pytest.mark.parametrize(
    "store,err",
    [
        (FakeRelayStore(configured=False), RelayNotConfiguredError),
        (FakeRelayStore(seen=None), RelayStaleError),
        (FakeRelayStore(seen=NOW - timedelta(hours=27)), RelayStaleError),
    ],
)
def test_relay_problems_are_loud(store, err):
    with pytest.raises(err):
        RelaySource(store, stale_hours=26, clock=lambda: NOW).ensure_session()


def test_stale_relay_fails_the_run(store):
    from test_sync import FakeSink

    from wiselink.sync import run_sync

    src = RelaySource(FakeRelayStore(seen=NOW - timedelta(days=3)), stale_hours=26, clock=lambda: NOW)
    r = run_sync(Settings.from_env({}), store, src, FakeSink(), now=NOW, sleep=lambda s: None, mass_unit="kg")
    assert r.exit_code == 1 and r.category == "relay_stale"


def test_full_relay_run_no_duplicates(store):
    from test_sync import FakeSink

    from wiselink.sync import run_sync

    src = RelaySource(FakeRelayStore([row(1, 30), row(2, 90)]), stale_hours=26, clock=lambda: NOW)
    sink = FakeSink()
    for _ in range(3):
        r = run_sync(Settings.from_env({}), store, src, sink, now=NOW, sleep=lambda s: None, mass_unit="kg")
        assert r.outcome == "ok"
    assert [w.key for w in sink.uploads] == ["hc:rec-2", "hc:rec-1"]


def test_relay_token_shape():
    token, digest = new_relay_token()
    assert len(token) >= 43 and set(token) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    assert digest == hashlib.sha256(token.encode()).hexdigest()
    assert new_relay_token()[0] != token


def test_source_config():
    assert Settings.from_env({}).source == "relay"
    assert Settings.from_env({"WISELINK_SOURCE": "wyze"}).source == "wyze"
    assert Settings.from_env({}).relay_stale_hours == 26
    from wiselink.errors import ConfigError

    with pytest.raises(ConfigError):
        Settings.from_env({"WISELINK_SOURCE": "fitbit"})


def test_ingest_url_from_pooler_and_direct_urls():
    from wiselink.cli import ingest_url_from_database_url

    ref = "ghjbcovcnovpakjqamyx"
    want = f"https://{ref}.supabase.co/functions/v1/wiselink-ingest"
    pooler = f"postgresql://wiselink_sync.{ref}:pw@aws-0-us-east-2.pooler.supabase.com:5432/postgres"
    direct = f"postgresql://wiselink_sync:pw@db.{ref}.supabase.co:5432/postgres"
    assert ingest_url_from_database_url(pooler) == want
    assert ingest_url_from_database_url(direct) == want
    assert ingest_url_from_database_url("postgresql://wiselink_sync:pw@localhost/db") is None
    assert ingest_url_from_database_url(None) is None


def test_pairing_code_shape():
    from wiselink.cli import pairing_code, valid_ingest_url

    url = "https://ghjbcovcnovpakjqamyx.supabase.co/functions/v1/wiselink-ingest"
    token, _ = new_relay_token()
    assert pairing_code(url, token).split(" ") == ["wiselink-pair", "v1", url, token]
    assert valid_ingest_url(url)
    assert not valid_ingest_url(url + "/")
    assert not valid_ingest_url(url + "\n")
    assert not valid_ingest_url("https://-bad.supabase.co/functions/v1/wiselink-ingest")


def test_bad_url_override_keeps_old_token(monkeypatch):
    import argparse

    import pytest

    from wiselink import cli
    from wiselink.errors import ConfigError

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    opened = []
    monkeypatch.setattr(cli, "_open", lambda s: opened.append(s))
    args = argparse.Namespace(url="https://ghjbcovcnovpakjqamyx.supabase.co/functions/v1/wiselink-ingest/")
    with pytest.raises(ConfigError):
        cli.cmd_relay_token(cli.Settings.from_env({}), args)
    assert opened == []
