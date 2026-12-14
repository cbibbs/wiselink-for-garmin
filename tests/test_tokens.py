"""Token lifecycle (SPEC 6, FR-8, FR-9) and encryption (ADR-0003)."""

import json

import pytest
from conftest import MemoryStore

from wiselink import crypto
from wiselink.errors import ConfigError, DecryptError, GarminAuthError, WyzeAuthError
from wiselink.garmin_sink import GarminSink, parse_weigh_ins
from wiselink.store import SecretBox, SecretRow
from wiselink.wyze_source import REFRESH_AFTER_SECONDS, WyzeSource


# ---------- crypto ----------
def test_roundtrip(key):
    nonce, ct = crypto.encrypt(key, "wyze", b"hello")
    assert crypto.decrypt(key, "wyze", nonce, ct) == b"hello"
    assert b"hello" not in ct


def test_row_name_is_bound(key):
    nonce, ct = crypto.encrypt(key, "wyze", b"hello")
    with pytest.raises(DecryptError):
        crypto.decrypt(key, "garmin", nonce, ct)


def test_wrong_key_and_tamper(key):
    nonce, ct = crypto.encrypt(key, "wyze", b"hello")
    with pytest.raises(DecryptError):
        crypto.decrypt(crypto.parse_key(crypto.generate_key()), "wyze", nonce, ct)
    with pytest.raises(DecryptError):
        crypto.decrypt(key, "wyze", nonce, bytes([ct[0] ^ 1]) + ct[1:])


@pytest.mark.parametrize("bad", [None, "", "not base64!!", "c2hvcnQ="])
def test_bad_keys(bad):
    with pytest.raises(ConfigError):
        crypto.parse_key(bad)


def test_nonces_unique(key):
    assert len({crypto.encrypt(key, "wyze", b"x")[0] for _ in range(200)}) == 200


# ---------- Wyze ----------
class FakeScales:
    def __init__(self, client):
        self.client = client

    def get_records(self, **kw):
        self.client.calls.append(kw)
        if self.client.expired_once and self.client._token == "old-access":
            from wyze_sdk.errors import WyzeApiError

            raise WyzeApiError("expired", {"code": 2001, "msg": "AccessTokenError"})
        return ["r1"]


class FakeWyzeClient:
    instances: list = []

    def __init__(self, token=None, refresh_token=None, expired_once=False, store=None):
        self._token = token
        self._refresh_token = refresh_token
        self._user_id = None
        self.calls = []
        self.expired_once = expired_once
        self.store = store
        FakeWyzeClient.instances.append(self)

    def refresh_token(self):
        self._token = "new-access"
        self._refresh_token = "new-refresh"

    @property
    def scales(self):
        return FakeScales(self)


def save_wyze(box, issued_at):
    box.save(
        "wyze",
        {
            "access_token": "old-access",
            "refresh_token": "old-refresh",
            "user_id": "u1",
            "scale_model": "WL_SCU",
            "issued_at": issued_at,
        },
    )


def test_wyze_fresh_token_no_refresh(box, store):
    save_wyze(box, 1000)
    src = WyzeSource(box, client_factory=FakeWyzeClient, clock=lambda: 1000 + 60)
    assert src.fetch(None, None) == ["r1"]
    assert not src.refreshed
    call = FakeWyzeClient.instances[-1].calls[-1]
    assert call["device_model"] == "WL_SCU" and call["user_id"] == "u1"


def test_wyze_old_token_refreshed_and_persisted_first(box, store, key):
    save_wyze(box, 0)
    src = WyzeSource(box, client_factory=FakeWyzeClient, clock=lambda: REFRESH_AFTER_SECONDS + 10)
    src.ensure_session()
    stored = SecretBox(store, key).load("wyze")
    assert stored["access_token"] == "new-access" and stored["refresh_token"] == "new-refresh"
    assert stored["user_id"] == "u1"


def test_wyze_refresh_on_expired_error(box, store, key):
    save_wyze(box, 1000)

    def factory(**kw):
        return FakeWyzeClient(expired_once=True, **kw)

    src = WyzeSource(box, client_factory=factory, clock=lambda: 1001)
    assert src.fetch(None, None) == ["r1"]
    assert SecretBox(store, key).load("wyze")["access_token"] == "new-access"


def test_wyze_refresh_persist_failure_is_loud(box, store):
    save_wyze(box, 0)
    store.fail_on.add("put_secret")
    src = WyzeSource(box, client_factory=FakeWyzeClient, clock=lambda: REFRESH_AFTER_SECONDS + 10)
    from wiselink.errors import LedgerError

    with pytest.raises(LedgerError):
        src.ensure_session()


def test_wyze_missing_session(box):
    with pytest.raises(WyzeAuthError):
        WyzeSource(box, client_factory=FakeWyzeClient).ensure_session()


def test_wyze_scale_model_override(box):
    save_wyze(box, 1000)
    assert WyzeSource(box, scale_model="WL_SC2").scale_model == "WL_SC2"


# ---------- Garmin ----------
class FakeGarminClient:
    def __init__(self, api):
        self.api = api

    def dumps(self):
        return self.api.tokens


class FakeGarmin:
    def __init__(self, rotate=False, fail_login=False, upload_resp=None):
        self.rotate = rotate
        self.fail_login = fail_login
        self.tokens = None
        self.client = FakeGarminClient(self)
        self.uploads = []
        self.upload_resp = upload_resp or {"detailedImportResult": {"successes": [], "failures": []}}

    def login(self, tokenstore=None):
        if self.fail_login:
            raise RuntimeError("401 body with token xyz")
        self.tokens = tokenstore
        if self.rotate:
            self.tokens = json.dumps({"di_token": "rotated-access", "di_refresh_token": "rotated-refresh"})

    def add_body_composition(self, **kw):
        self.uploads.append(kw)
        return self.upload_resp


def save_garmin(box):
    box.save("garmin", {"tokens": json.dumps({"di_token": "a" * 20, "di_refresh_token": "b" * 20})})


def test_garmin_rotation_persisted(box, store, key):
    save_garmin(box)
    sink = GarminSink(box, factory=lambda: FakeGarmin(rotate=True))
    sink.connect()
    assert "rotated-refresh" in SecretBox(store, key).load("garmin")["tokens"]


def test_garmin_no_rotation_no_write(box, store):
    save_garmin(box)
    before = store.secrets["garmin"]
    GarminSink(box, factory=FakeGarmin).connect()
    assert store.secrets["garmin"] is before


def test_garmin_login_failure_is_auth_error(box):
    save_garmin(box)
    with pytest.raises(GarminAuthError) as e:
        GarminSink(box, factory=lambda: FakeGarmin(fail_login=True)).connect()
    assert "xyz" not in str(e.value)


def test_garmin_missing_session(box):
    with pytest.raises(GarminAuthError):
        GarminSink(box, factory=FakeGarmin).connect()


def test_garmin_import_failure_detected(box, settings):
    from conftest import Rec

    from wiselink.errors import GarminUploadError
    from wiselink.mapping import map_record

    save_garmin(box)
    fake = FakeGarmin(upload_resp={"detailedImportResult": {"failures": [{"messages": ["dup"]}]}})
    sink = GarminSink(box, factory=lambda: fake)
    sink.connect()
    with pytest.raises(GarminUploadError):
        sink.upload(map_record(Rec("1", 1_765_000_000_000, 180.0), "lb"), settings.timezone)


def test_parse_weigh_ins_shapes():
    data = {
        "dailyWeightSummaries": [
            {"allWeightMetrics": [{"timestampGMT": 1_765_000_000_000, "weight": 81646.6}, {"bad": 1}]}
        ],
        "dateWeightList": [{"date": 1_765_000_100_000, "weight": 80000}],
    }
    out = parse_weigh_ins(data)
    assert len(out) == 2 and abs(out[0].weight_kg - 81.6466) < 1e-6
    assert parse_weigh_ins(None) == [] and parse_weigh_ins({"x": 1}) == []


def test_garmin_web_only_session_is_not_reusable():
    from wiselink.garmin_sink import reusable_garmin_tokens

    assert reusable_garmin_tokens(json.dumps({"di_token": "a", "di_refresh_token": "r", "di_client_id": "c"}))
    assert not reusable_garmin_tokens(json.dumps({"di_token": None, "di_refresh_token": None, "di_client_id": None}))
    assert not reusable_garmin_tokens(json.dumps({"di_token": "a", "di_refresh_token": None}))
    assert not reusable_garmin_tokens("not json")


def test_stale_key_writer_cannot_overwrite_rotated_row(key):
    from wiselink import crypto
    from wiselink.errors import SecretStoreError

    store = MemoryStore()
    old = SecretBox(store, key)
    old.save("garmin", {"tokens": "t1"})
    stale = SecretBox(store, key)
    assert stale.load("garmin") == {"tokens": "t1"}  # a sync loads generation 1
    new_key = crypto.parse_key(crypto.generate_key())
    row = store.get_secret("garmin")
    nonce, ct = crypto.encrypt(new_key, "garmin", crypto.decrypt(key, "garmin", row.nonce, row.ciphertext))
    store.replace_secrets({"garmin": (SecretRow(nonce, ct, row.key_version + 1), row.key_version)})
    with pytest.raises(SecretStoreError):
        stale.save("garmin", {"tokens": "t2"})
    assert SecretBox(store, new_key).load("garmin") == {"tokens": "t1"}


def test_fresh_login_keeps_row_generation(key):
    store = MemoryStore()
    store.put_secret("garmin", SecretRow(b"n" * 12, b"x", 3))
    SecretBox(store, key).save("garmin", {"tokens": "t"})  # e.g. `wiselink auth garmin`
    assert store.get_secret("garmin").key_version == 3
