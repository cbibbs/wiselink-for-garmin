"""Integration tests against a real Postgres with sql/001_schema.sql and sql/002_relay.sql applied.

Skipped unless WISELINK_TEST_DATABASE_URL (role wiselink_sync) and
WISELINK_TEST_ADMIN_URL (owner role) are set. See CONTRIBUTING notes in README.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest

DSN = os.environ.get("WISELINK_TEST_DATABASE_URL")
ADMIN = os.environ.get("WISELINK_TEST_ADMIN_URL")
pytestmark = pytest.mark.skipif(not (DSN and ADMIN), reason="no test database configured")


@pytest.fixture
def pg():
    import psycopg

    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("update wiselink.run_lease set holder = null, expires_at = 'epoch'")
        c.execute("truncate wiselink.secret, wiselink.ledger, wiselink.run")
    from wiselink.store import PostgresStore

    s = PostgresStore(DSN)
    yield s
    s.close()


def test_secret_roundtrip_is_ciphertext(pg, key):
    import psycopg

    from wiselink.store import SecretBox

    box = SecretBox(pg, key)
    box.save("wyze", {"access_token": "plain-token-value"})
    assert box.load("wyze") == {"access_token": "plain-token-value"}
    with psycopg.connect(ADMIN) as c:
        raw = c.execute("select ciphertext from wiselink.secret where name='wyze'").fetchone()[0]
    assert b"plain-token-value" not in bytes(raw)


def test_lease_is_exclusive(pg):
    from wiselink.store import PostgresStore

    other = PostgresStore(DSN)
    assert pg.acquire_lease("a")
    assert not other.acquire_lease("b")
    pg.release_lease("a")
    assert other.acquire_lease("b")
    other.release_lease("b")
    other.close()


def test_ledger_unique_instant(pg):
    t = datetime(2026, 12, 1, 12, tzinfo=UTC)
    pg.ledger_insert_pending("wyze:1", t, 80)
    pg.ledger_insert_pending("wyze:2", t, 80)  # same instant, ignored
    rows = pg.ledger_rows(["wyze:1", "wyze:2"], [t])
    assert [r.key for r in rows] == ["wyze:1"]
    pg.ledger_set("wyze:1", "synced")
    pg.ledger_bump_attempts("wyze:1")
    r = pg.ledger_rows(["wyze:1"], [])[0]
    assert r.status == "synced" and r.attempts == 1


def test_runs(pg):
    from wiselink.store import RunCounts

    assert pg.last_complete_run_started_at() is None
    rid = pg.run_start()
    pg.run_finish(rid, "ok", "capped", RunCounts(1, 1, 0, 0))
    assert pg.last_complete_run_started_at() is None  # capped runs are not complete
    rid = pg.run_start()
    pg.run_finish(rid, "failed", "garmin_unavailable", RunCounts())
    assert pg.last_complete_run_started_at() is None
    rid = pg.run_start()
    pg.run_finish(rid, "ok", None, RunCounts(1, 1, 0, 0))
    assert pg.last_complete_run_started_at() is not None
    assert pg.status()["runs"][0][1] == "ok"


@pytest.mark.parametrize(
    "sql",
    [
        "delete from wiselink.ledger",
        "create table wiselink.x (id int)",
        "create table public.x (id int)",
        "drop table wiselink.ledger",
        "select * from auth.users",
    ],
)
def test_role_is_least_privilege(sql):
    import psycopg

    with psycopg.connect(DSN, autocommit=True) as c, pytest.raises(psycopg.Error):
        c.execute(sql)


def test_anon_and_authenticated_see_nothing():
    import psycopg

    with psycopg.connect(ADMIN, autocommit=True) as c:
        for role in ("anon", "authenticated"):
            c.execute(f"set role {role}")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("select * from wiselink.secret")
            c.execute("reset role")


def test_full_run_against_postgres(pg, settings):
    from conftest import NOW, Rec, ms
    from test_sync import FakeSink, FakeSource

    from wiselink.sync import run_sync

    src = FakeSource([Rec("1", ms(NOW - timedelta(minutes=30)), 180.0, body_fat=20)])
    sink = FakeSink()
    for _ in range(3):
        r = run_sync(settings, pg, src, sink, now=NOW, sleep=lambda s: None)
        assert r.outcome == "ok"
    assert len(sink.uploads) == 1


def test_relay_store_methods(pg):
    import psycopg

    from wiselink.relay_source import new_relay_token

    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("delete from wiselink.inbox")
        c.execute("delete from wiselink.relay_token")
    assert pg.relay_status() is None
    _, digest = new_relay_token()
    pg.set_relay_token_hash(digest)
    st = pg.relay_status()
    assert st and st["last_seen_at"] is None
    now = datetime.now(UTC)
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(
            "insert into wiselink.inbox (source_id, measured_at, weight_kg, origin) values "
            "('a', %s, 80, 'com.hualai'), ('old', %s, 80, 'com.hualai')",
            (now - timedelta(hours=1), now - timedelta(days=40)),
        )
    rows = pg.inbox_rows(now - timedelta(days=2), now)
    assert [r["source_id"] for r in rows] == ["a"]
    assert pg.prune_inbox(now - timedelta(days=31)) == 1
    assert pg.status()["relay"] is not None


def test_sync_role_cannot_insert_inbox():
    import psycopg

    with psycopg.connect(DSN, autocommit=True) as c, pytest.raises(psycopg.Error):
        c.execute("insert into wiselink.inbox (source_id, measured_at, weight_kg, origin) values ('x', now(), 80, 'o')")
