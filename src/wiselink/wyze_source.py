"""Wyze source: token reuse/refresh and scale record fetch (SPEC 6, FR-2, FR-9).

Exceptions from wyze-sdk embed raw API response bodies in their message, so
this module never logs or re-raises their text; it maps them to WiseLink
errors that carry only a category.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from .errors import ConfigError, WyzeAuthError, WyzeFetchError
from .log import register_secret
from .store import SecretBox

log = logging.getLogger(__name__)

ROW_NAME = "wyze"
REFRESH_AFTER_SECONDS = 20 * 3600
SUPPORTED_MODELS_HINT = "WL_SC2, WL_SC3, WL_SCU, WL_SCLET, WL_SCLVP, JA.SC, JA.SC2"


def _is_token_error(exc: Exception) -> bool:
    data = getattr(exc, "response", None)
    if isinstance(data, dict):
        code = str(data.get("code", data.get("errorCode", "")))
        msg = str(data.get("msg", ""))
        return code == "2001" or msg == "AccessTokenError"
    return False


def _default_client_factory(**kwargs: Any) -> Any:
    from wyze_sdk import Client

    return Client(**kwargs)


def bundle_from_client(client: Any, scale_model: str | None) -> dict[str, Any]:
    return {
        "access_token": client._token,
        "refresh_token": client._refresh_token,
        "user_id": client._user_id,
        "scale_model": scale_model,
        "issued_at": int(time.time()),
    }


class WyzeSource:
    def __init__(
        self,
        box: SecretBox,
        *,
        scale_model: str | None = None,
        family_member_id: str | None = None,
        client_factory: Callable[..., Any] = _default_client_factory,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._box = box
        self._scale_model_override = scale_model
        self._family_member_id = family_member_id
        self._factory = client_factory
        self._clock = clock
        self._bundle: dict[str, Any] | None = None
        self._client: Any = None
        self.refreshed = False

    def _load(self) -> dict[str, Any]:
        if self._bundle is None:
            bundle = self._box.load(ROW_NAME)
            if not bundle or not bundle.get("access_token") or not bundle.get("refresh_token"):
                raise WyzeAuthError("no Wyze session stored; run `wiselink auth wyze` locally")
            for k in ("access_token", "refresh_token", "user_id"):
                register_secret(bundle.get(k))
            self._bundle = bundle
        return self._bundle

    def _make_client(self) -> Any:
        b = self._load()
        client = self._factory(token=b["access_token"], refresh_token=b["refresh_token"])
        # The SDK only sets user_id on login(); restore it for record queries.
        client._user_id = b.get("user_id")
        return client

    def _refresh(self) -> None:
        if self.refreshed:
            raise WyzeAuthError("Wyze token rejected right after refresh")
        client = self._client or self._make_client()
        try:
            client.refresh_token()
        except Exception as e:
            raise WyzeAuthError("Wyze refresh failed; run `wiselink auth wyze` locally") from e
        new = dict(self._load())
        new["access_token"] = client._token
        new["refresh_token"] = client._refresh_token
        new["issued_at"] = int(self._clock())
        for k in ("access_token", "refresh_token"):
            register_secret(new.get(k))
        # FR-9: persist the rotated pair before using it.
        self._box.save(ROW_NAME, new)
        self._bundle = new
        self._client = self._make_client()
        self.refreshed = True
        log.info("Wyze session refreshed and stored")

    def ensure_session(self) -> None:
        b = self._load()
        self._client = self._make_client()
        if self._clock() - float(b.get("issued_at") or 0) > REFRESH_AFTER_SECONDS:
            self._refresh()

    @property
    def scale_model(self) -> str:
        model = self._scale_model_override or self._load().get("scale_model")
        if not model:
            raise ConfigError(
                f"scale model unknown; set WYZE_SCALE_MODEL ({SUPPORTED_MODELS_HINT}) or re-run `wiselink auth wyze`"
            )
        return str(model)

    def fetch(self, start: datetime, end: datetime) -> list[Any]:
        """Return scale records with ``start <= measure_ts <= end``."""
        if self._client is None:
            self.ensure_session()
        model = self.scale_model
        user = self._family_member_id or self._load().get("user_id")
        for attempt in (1, 2):
            try:
                return [
                    raw_record(r)
                    for r in self._client.scales.get_records(
                        device_model=model, user_id=user, start_time=start, end_time=end
                    )
                ]
            except Exception as e:
                if attempt == 1 and _is_token_error(e):
                    log.info("Wyze access token expired; refreshing")
                    self._refresh()
                    continue
                if _is_token_error(e):
                    raise WyzeAuthError("Wyze rejected the session") from e
                raise WyzeFetchError(f"Wyze record fetch failed ({type(e).__name__})") from e
        raise WyzeFetchError("unreachable")  # pragma: no cover


# Fields the mapper reads. ScaleRecord.weight is a property that always converts
# the API's kilograms to pounds, so the raw value is read from ``_weight``
# instead and every mass field stays in the API's own unit (ADR-0006).
_RAW_FIELDS = (
    "id",
    "measure_ts",
    "body_fat",
    "body_water",
    "muscle",
    "bone_mineral",
    "bmr",
    "metabolic_age",
    "body_vfr",
    "bmi",
)


def raw_record(record: Any) -> dict[str, Any]:
    if isinstance(record, dict):
        return dict(record)
    if not hasattr(record, "_weight"):
        return record  # already plain (tests, future SDKs)
    out = {name: getattr(record, name, None) for name in _RAW_FIELDS}
    out["weight"] = getattr(record, "_weight", None)
    return out
