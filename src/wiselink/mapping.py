"""Wyze record -> Garmin weigh-in mapping (SPEC section 4)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

LB_TO_KG = 0.45359237

# FIT field -> (wyze attribute, is_mass, lo, hi, as_int)
_OPTIONAL_FIELDS: dict[str, tuple[str, bool, float, float, bool]] = {
    "percent_fat": ("body_fat", False, 1, 75, False),
    "percent_hydration": ("body_water", False, 20, 80, False),
    "muscle_mass": ("muscle", True, 5, 200, False),
    "bone_mass": ("bone_mineral", True, 0.5, 10, False),
    "basal_met": ("bmr", False, 500, 5000, False),
    "metabolic_age": ("metabolic_age", False, 10, 99, True),
    "visceral_fat_rating": ("body_vfr", False, 1, 59, True),
    "bmi": ("bmi", False, 10, 80, False),
}

WEIGHT_MIN_KG = 20.0
WEIGHT_MAX_KG = 350.0


@dataclass(frozen=True)
class WeighIn:
    """A validated weigh-in ready for Garmin."""

    key: str
    source_id: str | None
    measured_at: datetime  # aware, UTC
    weight_kg: float
    composition: dict[str, float] = field(default_factory=dict)
    dropped_fields: tuple[str, ...] = ()

    def local_time(self, tz: ZoneInfo) -> datetime:
        return self.measured_at.astimezone(tz)

    def garmin_kwargs(self, tz: ZoneInfo) -> dict[str, Any]:
        """Arguments for ``Garmin.add_body_composition``.

        The timestamp is ISO 8601 with an explicit offset, never naive
        (SPEC 4.3)."""
        return {
            "timestamp": self.local_time(tz).isoformat(),
            "weight": round(self.weight_kg, 2),
            **{k: v for k, v in self.composition.items()},
        }


@dataclass(frozen=True)
class Rejected:
    key: str
    measured_at: datetime | None
    reason: str


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f == 0:
        return None  # Wyze reports 0 for "not measured"
    return f


def _get(record: Any, name: str) -> Any:
    if isinstance(record, dict):
        return record.get(name)
    return getattr(record, name, None)


def record_key(record: Any) -> str | None:
    explicit = _get(record, "key")
    if isinstance(explicit, str) and explicit:
        return explicit
    rid = _get(record, "id")
    if rid not in (None, "", "None"):
        return f"wyze:{rid}"
    ts = _num(_get(record, "measure_ts"))
    if ts is not None:
        return f"ts:{int(ts)}"
    return None


def measured_at(record: Any) -> datetime | None:
    ts = _num(_get(record, "measure_ts"))
    if ts is None or ts < 0:
        return None
    # Wyze sends epoch milliseconds. Guard against a seconds value sneaking in.
    seconds = ts / 1000 if ts > 1e11 else ts
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def to_kg(value: float, unit: str) -> float:
    return value * LB_TO_KG if unit == "lb" else value


def map_record(record: Any, mass_unit: str) -> WeighIn | Rejected:
    key = record_key(record)
    when = measured_at(record)
    if key is None or when is None:
        return Rejected(key or "unknown", when, "missing_timestamp")

    raw_weight = _num(_get(record, "weight"))
    if raw_weight is None:
        return Rejected(key, when, "missing_weight")
    weight_kg = to_kg(raw_weight, mass_unit)
    if not WEIGHT_MIN_KG <= weight_kg <= WEIGHT_MAX_KG:
        return Rejected(key, when, "weight_out_of_range")

    composition: dict[str, float] = {}
    dropped: list[str] = []
    for fit_name, (attr, is_mass, lo, hi, as_int) in _OPTIONAL_FIELDS.items():
        raw = _num(_get(record, attr))
        if raw is None:
            continue
        value = to_kg(raw, mass_unit) if is_mass else raw
        if not lo <= value <= hi or (fit_name == "muscle_mass" and value >= weight_kg):
            dropped.append(fit_name)
            continue
        composition[fit_name] = float(round(value)) if as_int else round(value, 2)

    rid = _get(record, "id")
    return WeighIn(
        key=key,
        source_id=None if rid in (None, "", "None") else str(rid),
        measured_at=when,
        weight_kg=weight_kg,
        composition=composition,
        dropped_fields=tuple(dropped),
    )
