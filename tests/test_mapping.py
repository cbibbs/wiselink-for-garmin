from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from conftest import Rec, ms

from wiselink.mapping import LB_TO_KG, Rejected, WeighIn, map_record

DET = ZoneInfo("America/Detroit")


def test_full_record_lb():
    r = Rec(
        "42",
        ms(datetime(2026, 12, 1, 12, 0, tzinfo=UTC)),
        180.0,
        body_fat=22.5,
        body_water=55.1,
        muscle=130.0,
        bone_mineral=7.0,
        bmr=1800,
        metabolic_age=38.4,
        body_vfr=9,
        bmi=25.1,
    )
    w = map_record(r, "lb")
    assert isinstance(w, WeighIn)
    assert w.key == "wyze:42"
    assert abs(w.weight_kg - 180 * LB_TO_KG) < 1e-9
    assert w.composition == {
        "percent_fat": 22.5,
        "percent_hydration": 55.1,
        "muscle_mass": round(130 * LB_TO_KG, 2),
        "bone_mass": round(7 * LB_TO_KG, 2),
        "basal_met": 1800,
        "metabolic_age": 38.0,
        "visceral_fat_rating": 9.0,
        "bmi": 25.1,
    }
    assert "active_met" not in w.composition  # never fabricated (SPEC 4.2)
    assert "physique_rating" not in w.composition


def test_kg_unit():
    w = map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 80.0), "kg")
    assert w.weight_kg == 80.0


def test_zero_means_absent():
    w = map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 180.0, body_fat=0, muscle=0), "lb")
    assert w.composition == {}


def test_out_of_range_optional_dropped():
    w = map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 180.0, body_fat=99, bmi=5), "lb")
    assert w.composition == {}
    assert set(w.dropped_fields) == {"percent_fat", "bmi"}


def test_muscle_not_heavier_than_body():
    w = map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 100.0, muscle=120.0), "kg")
    assert "muscle_mass" not in w.composition


def test_wrong_unit_rejected():
    # 180 "kg" read as kg is plausible, but 400 lb configured as kg is not.
    assert isinstance(map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 400.0), "kg"), Rejected)
    assert map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), 400.0), "kg").reason == "weight_out_of_range"


def test_missing_weight_and_timestamp():
    assert map_record(Rec("1", ms(datetime(2026, 1, 1, tzinfo=UTC)), None), "lb").reason == "missing_weight"
    assert map_record(Rec("1", None, 180.0), "lb").reason == "missing_timestamp"


def test_key_falls_back_to_timestamp():
    t = ms(datetime(2026, 1, 1, tzinfo=UTC))
    assert map_record(Rec(None, t, 180.0), "lb").key == f"ts:{t}"


def test_timezone_winter_est():
    # 07:30 EST == 12:30 UTC
    w = map_record(Rec("1", ms(datetime(2026, 1, 15, 12, 30, tzinfo=UTC)), 180.0), "lb")
    kw = w.garmin_kwargs(DET)
    assert kw["timestamp"] == "2026-01-15T07:30:00-05:00"
    assert datetime.fromisoformat(kw["timestamp"]) == w.measured_at


def test_timezone_summer_edt():
    # 07:30 EDT == 11:30 UTC
    w = map_record(Rec("1", ms(datetime(2026, 7, 15, 11, 30, tzinfo=UTC)), 180.0), "lb")
    assert w.garmin_kwargs(DET)["timestamp"] == "2026-07-15T07:30:00-04:00"


def test_timezone_dst_transition_day():
    # 2026-03-08 DST starts at 02:00 local. 03:15 EDT == 07:15 UTC.
    w = map_record(Rec("1", ms(datetime(2026, 3, 8, 7, 15, tzinfo=UTC)), 180.0), "lb")
    assert w.garmin_kwargs(DET)["timestamp"] == "2026-03-08T03:15:00-04:00"


def test_timezone_late_evening_crosses_utc_date():
    # 23:10 EST on Dec 11 is 04:10 UTC on Dec 12; local date must stay Dec 11.
    w = map_record(Rec("1", ms(datetime(2026, 12, 12, 4, 10, tzinfo=UTC)), 180.0), "lb")
    local = w.local_time(DET)
    assert local.date().isoformat() == "2026-12-11"
    assert w.garmin_kwargs(DET)["timestamp"].startswith("2026-12-11T23:10:00")


def test_timestamp_is_never_naive():
    w = map_record(Rec("1", ms(datetime(2026, 5, 1, tzinfo=UTC)), 180.0), "lb")
    assert datetime.fromisoformat(w.garmin_kwargs(DET)["timestamp"]).tzinfo is not None


def test_fit_timestamp_is_utc_instant():
    """garminconnect writes the FIT timestamp from the aware datetime; check the
    FIT encoder sees the same absolute instant."""
    from garminconnect.fit import FitEncoderWeight

    w = map_record(Rec("1", ms(datetime(2026, 1, 15, 12, 30, tzinfo=UTC)), 180.0), "lb")
    dt = datetime.fromisoformat(w.garmin_kwargs(DET)["timestamp"])
    enc = FitEncoderWeight()
    fit_epoch = datetime(1989, 12, 31, tzinfo=UTC)
    assert enc.timestamp(dt) == (w.measured_at - fit_epoch).total_seconds()


def test_real_sdk_scale_record_stays_in_kg():
    """Devin audit 1: ScaleRecord.weight converts to pounds; the adapter must read the raw kg."""
    from wyze_sdk.models.devices.scales import ScaleRecord

    from wiselink.wyze_source import raw_record

    r = ScaleRecord(id="9", measure_ts=1_765_000_000_000, weight=80.0, bone_mineral=3.2, muscle=55.0, body_fat=22.0)
    assert round(r.weight, 2) == 176.37  # the SDK property is pounds
    w = map_record(raw_record(r), "kg")
    assert w.weight_kg == 80.0
    assert w.composition["bone_mass"] == 3.2 and w.composition["muscle_mass"] == 55.0
    assert w.key == "wyze:9"
