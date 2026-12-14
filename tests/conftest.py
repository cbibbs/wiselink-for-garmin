from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from wiselink import crypto
from wiselink.config import Settings
from wiselink.store import LedgerRow, RunCounts, SecretBox, SecretRow


class MemoryStore:
    """In-memory implementation of the Store protocol for tests."""

    def __init__(self) -> None:
        self.secrets: dict[str, SecretRow] = {}
        self.ledger: dict[str, dict[str, Any]] = {}
        self.runs: list[dict[str, Any]] = []
        self.clock = NOW  # what run_start records as started_at
        self.lease_holder: str | None = None
        self.fail_on: set[str] = set()

    def _maybe_fail(self, op: str) -> None:
        if op in self.fail_on:
            from wiselink.errors import LedgerError

            raise LedgerError(op)

    def acquire_lease(self, holder: str, seconds: int = 900) -> bool:
        if self.lease_holder not in (None, holder):
            return False
        self.lease_holder = holder
        return True

    def release_lease(self, holder: str) -> None:
        if self.lease_holder == holder:
            self.lease_holder = None

    def get_secret(self, name: str) -> SecretRow | None:
        return self.secrets.get(name)

    def put_secret(self, name: str, row: SecretRow, expect_version: int | None = None) -> None:
        self._maybe_fail("put_secret")
        if expect_version is not None:
            cur = self.secrets.get(name)
            if cur is None or cur.key_version != expect_version:
                from wiselink.errors import SecretStoreError

                raise SecretStoreError("stale writer")
        self.secrets[name] = row

    def replace_secrets(self, rows) -> None:
        from wiselink.errors import SecretStoreError

        for name, (_row, expect) in rows.items():
            cur = self.secrets.get(name)
            if cur is None or cur.key_version != expect:
                raise SecretStoreError("changed during rotation")
        for name, (row, _expect) in rows.items():
            self.secrets[name] = row

    def ledger_rows(self, keys, instants):
        return [
            LedgerRow(k, v["measured_at"], v["status"], v["attempts"])
            for k, v in self.ledger.items()
            if k in keys or v["measured_at"] in instants
        ]

    def _instant_taken(self, measured_at) -> bool:
        return any(v["measured_at"] == measured_at for v in self.ledger.values())

    def ledger_insert_pending(self, key, measured_at, weight_kg):
        if key not in self.ledger and not self._instant_taken(measured_at):
            self.ledger[key] = {
                "measured_at": measured_at,
                "status": "pending",
                "attempts": 0,
                "reason": None,
            }

    def ledger_insert_rejected(self, key, measured_at, reason):
        if key not in self.ledger and not self._instant_taken(measured_at):
            self.ledger[key] = {
                "measured_at": measured_at,
                "status": "rejected",
                "attempts": 0,
                "reason": reason,
            }

    def ledger_set(self, key, status, reason=None):
        self._maybe_fail("ledger_set")
        self.ledger[key]["status"] = status
        self.ledger[key]["reason"] = reason

    def ledger_bump_attempts(self, key):
        self.ledger[key]["attempts"] += 1

    def last_complete_run_started_at(self):
        done = [r["started_at"] for r in self.runs if r["outcome"] == "ok" and r.get("category") != "capped"]
        return max(done) if done else None

    def first_run_started_at(self):
        return min((r["started_at"] for r in self.runs), default=None)

    def run_start(self) -> int:
        self.runs.append({"outcome": None, "started_at": self.clock})
        return len(self.runs) - 1

    def run_finish(self, run_id, outcome, category, counts: RunCounts) -> None:
        self.runs[run_id].update(outcome=outcome, category=category, counts=counts)

    def status(self):
        return {}


@dataclass
class Rec:
    """Stand-in for wyze_sdk ScaleRecord."""

    id: str | None
    measure_ts: int | None
    weight: float | None
    body_fat: float | None = None
    body_water: float | None = None
    muscle: float | None = None
    bone_mineral: float | None = None
    bmr: float | None = None
    metabolic_age: float | None = None
    body_vfr: float | None = None
    bmi: float | None = None


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


@pytest.fixture
def key() -> bytes:
    return crypto.parse_key(crypto.generate_key())


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def box(store, key) -> SecretBox:
    return SecretBox(store, key)


@pytest.fixture
def settings() -> Settings:
    return Settings.from_env({"TIMEZONE": "America/Detroit"})


NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
