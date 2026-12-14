"""Persistence: encrypted secrets, dedupe ledger, run history, run lease
(ADR-0002, SPEC section 5)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from . import crypto
from .errors import ConfigError, LedgerError, SecretStoreError

log = logging.getLogger(__name__)

LEASE_SECONDS = 15 * 60


@dataclass(frozen=True)
class SecretRow:
    nonce: bytes
    ciphertext: bytes
    key_version: int


@dataclass(frozen=True)
class LedgerRow:
    key: str
    measured_at: datetime
    status: str
    attempts: int


@dataclass
class RunCounts:
    fetched: int = 0
    uploaded: int = 0
    reconciled: int = 0
    rejected: int = 0


class Store(Protocol):
    def acquire_lease(self, holder: str, seconds: int = LEASE_SECONDS) -> bool: ...
    def release_lease(self, holder: str) -> None: ...
    def get_secret(self, name: str) -> SecretRow | None: ...
    def put_secret(self, name: str, row: SecretRow, expect_version: int | None = None) -> None: ...
    def replace_secrets(self, rows: dict[str, tuple[SecretRow, int]]) -> None: ...
    def ledger_rows(self, keys: list[str], instants: list[datetime]) -> list[LedgerRow]: ...
    def ledger_insert_pending(self, key: str, measured_at: datetime, weight_kg: float) -> None: ...
    def ledger_set(self, key: str, status: str, reason: str | None = None) -> None: ...
    def ledger_bump_attempts(self, key: str) -> None: ...
    def ledger_insert_rejected(self, key: str, measured_at: datetime, reason: str) -> None: ...
    def last_complete_run_started_at(self) -> datetime | None: ...
    def first_run_started_at(self) -> datetime | None: ...
    def run_start(self) -> int: ...
    def run_finish(self, run_id: int, outcome: str, category: str | None, counts: RunCounts) -> None: ...
    def status(self) -> dict[str, Any]: ...


class SecretBox:
    """Encrypts JSON token bundles before they reach the store."""

    def __init__(self, store: Store, key: bytes, key_version: int = 1) -> None:
        self._store = store
        self._key = key
        self._key_version = key_version
        # Key generation of each row as loaded. A save only replaces that same
        # generation, so a process still holding a key that `rotate-key` has
        # since replaced cannot overwrite the rotated row (audit A2-3).
        self._loaded: dict[str, int] = {}

    def load(self, name: str) -> dict[str, Any] | None:
        row = self._store.get_secret(name)
        if row is None:
            return None
        self._loaded[name] = row.key_version
        plaintext = crypto.decrypt(self._key, name, row.nonce, row.ciphertext)
        try:
            data = json.loads(plaintext)
        except ValueError as e:
            raise SecretStoreError("stored secret is not valid JSON") from e
        if not isinstance(data, dict):
            raise SecretStoreError("stored secret has unexpected shape")
        return data

    def save(self, name: str, data: dict[str, Any]) -> None:
        nonce, ct = crypto.encrypt(self._key, name, json.dumps(data, separators=(",", ":")).encode())
        if name in self._loaded:
            version = self._loaded[name]
            self._store.put_secret(name, SecretRow(nonce, ct, version), expect_version=version)
            return
        existing = self._store.get_secret(name)  # a fresh login replaces the row in its current generation
        self._store.put_secret(name, SecretRow(nonce, ct, existing.key_version if existing else self._key_version))


_CONNECT_HINTS = (
    (
        "password authentication failed",
        "password rejected; check the user is wiselink_sync.<project-ref> "
        "and the password matches `alter role wiselink_sync`",
    ),
    ("tenant or user not found", "pooler does not know this user; the user must be wiselink_sync.<project-ref>"),
    ("could not translate host name", "host name not found; copy the Session pooler host from Supabase"),
    ("nodename nor servname", "host name not found; copy the Session pooler host from Supabase"),
    ("timeout", "connection timed out; check the host and port 5432, or whether the project is paused"),
    ("connection refused", "connection refused; check the host and port 5432"),
    ("ssl", "TLS problem; make sure the URL ends with ?sslmode=require"),
)


def connect_hint(exc: Exception) -> str:
    """A fixed, non-sensitive hint for a connection failure. The driver's own
    message is matched but never echoed, since it can contain host and user
    details."""
    text = str(exc).lower()
    for needle, hint in _CONNECT_HINTS:
        if needle in text:
            return hint
    return f"{type(exc).__name__}; check DATABASE_URL"


def _is_local(dsn: str) -> bool:
    """True only when the DSN itself names this machine (tests, local dev).
    An omitted host or a non-loopback ``hostaddr`` (from the DSN or
    PGHOSTADDR) never counts as local, so neither can bypass certificate
    verification (audit A2-2)."""
    import os

    from psycopg.conninfo import conninfo_to_dict

    try:
        params = conninfo_to_dict(dsn)
    except Exception:  # malformed DSN: let connect() report it
        return False
    # An explicit host in the DSN overrides PGHOST, but an inherited
    # PGHOSTADDR still decides where libpq connects.
    hostaddr = str(params.get("hostaddr") or os.environ.get("PGHOSTADDR") or "")
    if hostaddr and any(a.strip() not in ("127.0.0.1", "::1") for a in hostaddr.split(",")):
        return False
    host = str(params.get("host") or "")
    if not host:
        return False
    return all(h.strip() in ("localhost", "127.0.0.1", "::1") or h.strip().startswith("/") for h in host.split(","))


class PostgresStore:
    """Store backed by the ``wiselink`` schema. Each method is its own
    transaction (autocommit) so a crash never loses an earlier write, which
    matters for rotated tokens (FR-9)."""

    def __init__(self, dsn: str, ssl_root_cert: str | None = None) -> None:
        import psycopg  # imported lazily so tests do not need a database

        tls: dict[str, str] = {}
        if ssl_root_cert:
            # Verify the server certificate and host name against the given CA (audit A1-4).
            import os
            import tempfile

            fd, path = tempfile.mkstemp(prefix="wiselink-ca-", suffix=".pem")
            with os.fdopen(fd, "w") as f:
                f.write(ssl_root_cert)
            tls = {"sslmode": "verify-full", "sslrootcert": path}
        elif not _is_local(dsn):
            # Without the CA, sslmode=require encrypts but cannot detect an
            # impostor server, so refuse rather than warn (audit A2-2).
            raise ConfigError("DATABASE_SSL_ROOT_CERT is required to verify the database server (README step 4a)")
        try:
            self._conn = psycopg.connect(dsn, autocommit=True, connect_timeout=15, **tls)
        except psycopg.Error as e:
            raise LedgerError("could not connect to the database: " + connect_hint(e)) from e
        finally:
            if tls:
                import os

                os.unlink(tls["sslrootcert"])  # only needed during the TLS handshake
        self._psycopg = psycopg

    def close(self) -> None:
        self._conn.close()

    def _exec(self, sql: str, params: tuple | dict = ()) -> list[tuple]:
        try:
            with self._conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []
        except self._psycopg.Error as e:
            raise LedgerError(f"database error ({type(e).__name__})") from e

    def acquire_lease(self, holder: str, seconds: int = LEASE_SECONDS) -> bool:
        rows = self._exec(
            "update wiselink.run_lease set holder = %s, expires_at = now() + make_interval(secs => %s) "
            "where id and (expires_at < now() or holder = %s) returning holder",
            (holder, seconds, holder),
        )
        return bool(rows)

    def release_lease(self, holder: str) -> None:
        self._exec(
            "update wiselink.run_lease set holder = null, expires_at = 'epoch' where id and holder = %s",
            (holder,),
        )

    def get_secret(self, name: str) -> SecretRow | None:
        rows = self._exec("select nonce, ciphertext, key_version from wiselink.secret where name = %s", (name,))
        if not rows:
            return None
        nonce, ct, ver = rows[0]
        return SecretRow(bytes(nonce), bytes(ct), int(ver))

    def put_secret(self, name: str, row: SecretRow, expect_version: int | None = None) -> None:
        if expect_version is None:
            self._exec(
                "insert into wiselink.secret (name, nonce, ciphertext, key_version, updated_at) "
                "values (%s, %s, %s, %s, now()) on conflict (name) do update set "
                "nonce = excluded.nonce, ciphertext = excluded.ciphertext, "
                "key_version = excluded.key_version, updated_at = now()",
                (name, row.nonce, row.ciphertext, row.key_version),
            )
            return
        updated = self._exec(
            "update wiselink.secret set nonce = %s, ciphertext = %s, key_version = %s, updated_at = now() "
            "where name = %s and key_version = %s returning name",
            (row.nonce, row.ciphertext, row.key_version, name, expect_version),
        )
        if not updated:
            raise SecretStoreError(f"{name} session was re-encrypted by another process; not overwritten")

    def replace_secrets(self, rows: dict[str, tuple[SecretRow, int]]) -> None:
        """Replace several rows in one transaction, each only if it is still
        in the expected key generation (key rotation, audit A2-3)."""
        try:
            with self._conn.transaction(), self._conn.cursor() as cur:
                for name, (row, expect) in rows.items():
                    cur.execute(
                        "update wiselink.secret set nonce = %s, ciphertext = %s, key_version = %s, "
                        "updated_at = now() where name = %s and key_version = %s returning name",
                        (row.nonce, row.ciphertext, row.key_version, name, expect),
                    )
                    if not cur.fetchall():
                        raise SecretStoreError(f"{name} session changed during rotation; nothing was changed")
        except self._psycopg.Error as e:
            raise LedgerError(f"database error ({type(e).__name__})") from e

    def ledger_rows(self, keys: list[str], instants: list[datetime]) -> list[LedgerRow]:
        if not keys and not instants:
            return []
        rows = self._exec(
            "select key, measured_at, status, attempts from wiselink.ledger "
            "where key = any(%s) or measured_at = any(%s)",
            (keys, instants),
        )
        return [LedgerRow(k, m, s, a) for k, m, s, a in rows]

    def ledger_insert_pending(self, key: str, measured_at: datetime, weight_kg: float) -> None:
        self._exec(
            "insert into wiselink.ledger (key, measured_at, weight_kg, status) "
            "values (%s, %s, %s, 'pending') on conflict do nothing",
            (key, measured_at, round(weight_kg, 2)),
        )

    def ledger_insert_rejected(self, key: str, measured_at: datetime, reason: str) -> None:
        self._exec(
            "insert into wiselink.ledger (key, measured_at, weight_kg, status, reason) "
            "values (%s, %s, 0, 'rejected', %s) on conflict do nothing",
            (key, measured_at, reason),
        )

    def ledger_set(self, key: str, status: str, reason: str | None = None) -> None:
        self._exec(
            "update wiselink.ledger set status = %s, reason = %s, updated_at = now() where key = %s",
            (status, reason, key),
        )

    def ledger_bump_attempts(self, key: str) -> None:
        self._exec(
            "update wiselink.ledger set attempts = attempts + 1, updated_at = now() where key = %s",
            (key,),
        )

    def last_complete_run_started_at(self) -> datetime | None:
        """Start of the latest run that finished ok and was not cut short by the upload cap."""
        rows = self._exec(
            "select started_at from wiselink.run where outcome = 'ok' and category is distinct from 'capped' "
            "order by started_at desc limit 1"
        )
        return rows[0][0] if rows else None

    def first_run_started_at(self) -> datetime | None:
        """Start of the very first run, so a capped or failed backfill keeps its original lower bound."""
        rows = self._exec("select min(started_at) from wiselink.run")
        return rows[0][0] if rows else None

    def run_start(self) -> int:
        return int(self._exec("insert into wiselink.run default values returning id")[0][0])

    def run_finish(self, run_id: int, outcome: str, category: str | None, counts: RunCounts) -> None:
        self._exec(
            "update wiselink.run set finished_at = now(), outcome = %s, category = %s, "
            "fetched = %s, uploaded = %s, reconciled = %s, rejected = %s where id = %s",
            (outcome, category, counts.fetched, counts.uploaded, counts.reconciled, counts.rejected, run_id),
        )

    # ---- relay (ADR-0008) ----
    def inbox_rows(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        cols = ("source_id", "measured_at", "weight_kg", "body_fat_pct", "body_water_kg", "bone_kg", "bmr_kcal_day")
        rows = self._exec(
            "select source_id, measured_at, weight_kg, body_fat_pct, body_water_kg, bone_kg, bmr_kcal_day "
            "from wiselink.inbox where measured_at between %s and %s order by measured_at",
            (start, end),
        )
        return [dict(zip(cols, r, strict=True)) for r in rows]

    def relay_status(self) -> dict[str, Any] | None:
        rows = self._exec("select created_at, last_seen_at, last_count from wiselink.relay_token where id")
        if not rows:
            return None
        created, seen, count = rows[0]
        return {"created_at": created, "last_seen_at": seen, "last_count": count}

    def set_relay_token_hash(self, sha256_hex: str) -> None:
        self._exec(
            "insert into wiselink.relay_token (id, token_sha256) values (true, %s) "
            "on conflict (id) do update set token_sha256 = excluded.token_sha256, "
            "created_at = now(), last_seen_at = null, last_count = null",
            (sha256_hex,),
        )

    def prune_inbox(self, before: datetime, hard_before: datetime) -> int:
        """Delete inbox rows older than ``before`` that the ledger has
        finished with (synced or rejected), and any row older than
        ``hard_before`` (audit A2-4)."""
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    "delete from wiselink.inbox i where i.measured_at < %(hard)s or (i.measured_at < %(before)s "
                    "and exists (select 1 from wiselink.ledger l where l.measured_at = i.measured_at "
                    "and l.status in ('synced', 'rejected')))",
                    {"before": before, "hard": hard_before},
                )
                return cur.rowcount or 0
        except self._psycopg.Error as e:
            raise LedgerError(f"database error ({type(e).__name__})") from e

    def status(self) -> dict[str, Any]:
        runs = self._exec(
            "select started_at, outcome, category, fetched, uploaded, reconciled, rejected "
            "from wiselink.run order by id desc limit 10"
        )
        counts = dict(self._exec("select status, count(*) from wiselink.ledger group by status"))
        secrets = dict(self._exec("select name, updated_at from wiselink.secret"))
        try:
            relay = self.relay_status()
        except LedgerError:
            relay = None  # 002_relay.sql not applied
        return {"runs": runs, "ledger": counts, "secrets_updated": secrets, "relay": relay}
