"""Deterministic two-sided CUSUM rules for sieve calibration standards.

The module intentionally has no framework or database imports so the numerical
rule can be exercised directly.  Error is measured grams minus nominal grams.
"""
from __future__ import annotations

from typing import Any, Iterable

FINE = "fine"
MEDIUM = "medium"
COARSE = "coarse"
CUSUM_BINS = (FINE, MEDIUM, COARSE)

ALLOWANCE_G = 2
ALLOWABLE_DEVIATION_G = 2
TOLERANCE_G = 2
TRIP_LIMIT_G = 10
THRESHOLD_G = 10
STOP_LIMIT_G = 10

ALLOWANCE = ALLOWANCE_G
LIMIT = TRIP_LIMIT_G


def _number(value: Any) -> float:
    if isinstance(value, bool):
        return int(value)
    return float(value)


def _as_error(value: Any) -> float:
    if isinstance(value, dict):
        for key in ("error_g", "error", "deviation_g", "deviation"):
            if key in value and value[key] is not None:
                return _number(value[key])
        actual = value.get("actual_g", value.get("actual"))
        nominal = value.get("nominal_g", value.get("nominal"))
        if actual is not None and nominal is not None:
            return _number(actual) - _number(nominal)
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        return _number(value[0]) - _number(value[1])
    return _number(value)


def cusum_series(
    errors: Iterable[float],
    allowance_g: float = ALLOWANCE_G,
    trip_limit_g: float = TRIP_LIMIT_G,
) -> dict[str, Any]:
    """Return the standard tabular two-sided CUSUM sequence.

    ``allowance_g`` is the slack subtracted from each signed deviation.  A
    side trips only when its cumulative value is strictly greater than
    ``trip_limit_g`` ("超过").
    """
    upper = 0.0
    lower = 0.0
    points: list[dict[str, Any]] = []
    trip_index: int | None = None

    for index, raw_error in enumerate(errors):
        error = _as_error(raw_error)
        upper = max(0.0, upper + error - allowance_g)
        lower = max(0.0, lower - error - allowance_g)
        upper_tripped = upper > trip_limit_g
        lower_tripped = lower > trip_limit_g
        side = "upper" if upper_tripped else "lower" if lower_tripped else None
        if side is not None and trip_index is None:
            trip_index = index
        points.append({
            "index": index,
            "error_g": error,
            # Canonical names.
            "upper_g": upper,
            "lower_g": lower,
            # Compatibility aliases used by quality-control callers.
            "positive_g": upper,
            "negative_g": lower,
            "c_plus": upper,
            "c_minus": lower,
            "upper_tripped": upper_tripped,
            "lower_tripped": lower_tripped,
            "tripped": side is not None,
            "side": side,
        })

    return {
        "allowance_g": allowance_g,
        "trip_limit_g": trip_limit_g,
        "points": points,
        "trip_index": trip_index,
        "tripped": trip_index is not None,
        "side": points[trip_index]["side"] if trip_index is not None else None,
    }


# Common direct-test aliases.
two_sided_cusum = cusum_series
cusum_errors = cusum_series
evaluate_cusum = cusum_series
calculate_cusum = cusum_series
tabular_cusum = cusum_series
cusum = cusum_series
cumulative_sum = cusum_series


def _time_key(row: dict[str, Any]) -> tuple[Any, ...]:
    when = row.get("measured_at")
    if when is None:
        when = row.get("occurred_at")
    if when is None:
        when = row.get("at")
    seq = row.get("posting_seq")
    if seq is None:
        seq = row.get("id", 0)
    if seq is None:
        seq = 0
    return (when, seq)


def judge_shift(
    standards: list[dict[str, Any]],
    calibrations: list[dict[str, Any]] | None = None,
    *,
    allowance_g: float = ALLOWANCE_G,
    trip_limit_g: float = TRIP_LIMIT_G,
    shift_code: str | None = None,
    machine_code: str | None = None,
) -> dict[str, Any]:
    """Re-judge one machine/shift from zero using actual measurement time."""
    def calibration_time(row):
        value = row.get("calibrated_at")
        return value if value is not None else row.get("at")

    calibrations = sorted(calibrations or [], key=calibration_time)
    ordered = sorted(standards, key=_time_key)

    groups: dict[int, list[dict[str, Any]]] = {}
    for standard in ordered:
        measured_at = standard.get("measured_at")
        if measured_at is None:
            measured_at = standard.get("occurred_at")
        if measured_at is None:
            measured_at = standard.get("at")
        reset_count = 0
        for calibration in calibrations:
            calibrated_at = calibration.get("calibrated_at")
            if calibrated_at is None:
                calibrated_at = calibration.get("at")
            if calibrated_at <= measured_at:
                reset_count += 1
        groups.setdefault(reset_count, []).append(standard)

    segments: list[dict[str, Any]] = []
    outages: list[dict[str, Any]] = []

    for reset_count in sorted(groups):
        items = groups[reset_count]
        reset_at = None
        if reset_count > 0 and reset_count - 1 < len(calibrations):
            reset_at = calibrations[reset_count - 1].get("calibrated_at") or calibrations[reset_count - 1].get("at")
        calibrated_at = None
        calibration_id = None
        if reset_count < len(calibrations):
            calibration = calibrations[reset_count]
            calibrated_at = calibration.get("calibrated_at") or calibration.get("at")
            calibration_id = calibration.get("id")

        bin_results: dict[str, dict[str, Any]] = {}
        trip_events: list[dict[str, Any]] = []
        for bin_name in CUSUM_BINS:
            bin_items = []
            for item in items:
                error = (item.get("errors") or {}).get(bin_name)
                if error is None:
                    error = item.get(f"{bin_name}_error_g")
                if error is not None:
                    bin_items.append(item)
            errors = [float((item.get("errors") or {}).get(bin_name, item.get(f"{bin_name}_error_g", 0)) or 0)
                      for item in bin_items]
            result = cusum_series(errors, allowance_g, trip_limit_g)
            bin_results[bin_name] = result
            if result["trip_index"] is not None:
                trip_index = result["trip_index"]
                trip_events.append({
                    "bin": bin_name,
                    "point": result["points"][trip_index],
                    "item": bin_items[trip_index],
                })

        segment = {
            "machine_code": machine_code,
            "shift_code": shift_code,
            "reset_at": reset_at,
            "calibrated_at": calibrated_at,
            "standards": items,
            "cusum": bin_results,
        }
        segments.append(segment)

        if trip_events:
            earliest_time = min(event["item"].get("measured_at") for event in trip_events)
            earliest_events = [
                event for event in trip_events
                if event["item"].get("measured_at") == earliest_time
            ]
            triggers = []
            for event in earliest_events:
                point = event["point"]
                item = event["item"]
                triggers.append({
                    "bin": event["bin"],
                    "side": point["side"],
                    "upper_g": point["upper_g"],
                    "lower_g": point["lower_g"],
                    "standard_id": item.get("id"),
                    "standard_code": item.get("code"),
                    "measured_at": item.get("measured_at"),
                })
            start_item = earliest_events[0]["item"]
            outage = {
                "machine_code": machine_code,
                "shift_code": shift_code,
                "started_at": start_item.get("measured_at"),
                "tripped_at": start_item.get("measured_at"),
                "stopped_at": start_item.get("measured_at"),
                "stop_at": start_item.get("measured_at"),
                "start_at": start_item.get("measured_at"),
                "from": start_item.get("measured_at"),
                "calibrated_at": calibrated_at,
                "ended_at": calibrated_at,
                "end_at": calibrated_at,
                "recovered_at": calibrated_at,
                "until": calibrated_at,
                "calibration_id": calibration_id,
                "open": calibrated_at is None,
                "triggers": triggers,
                "trigger_bins": [trigger["bin"] for trigger in triggers],
                "allowance_g": allowance_g,
                "trip_limit_g": trip_limit_g,
            }
            primary = triggers[0]
            outage["bin"] = primary["bin"]
            outage["side"] = primary["side"]
            outage["upper_g"] = primary["upper_g"]
            outage["lower_g"] = primary["lower_g"]
            outage["standard_id"] = primary["standard_id"]
            outage["standard_code"] = primary["standard_code"]
            outage["reason"] = (
                f"cusum:{primary['bin']}:{primary['side']}:"
                f"{primary['upper_g'] if primary['side'] == 'upper' else primary['lower_g']:g}>"
                f"{trip_limit_g:g}"
            )
            outages.append(outage)

    return {
        "machine_code": machine_code,
        "shift_code": shift_code,
        "allowance_g": allowance_g,
        "trip_limit_g": trip_limit_g,
        "segments": segments,
        "outages": outages,
        "stopped": any(outage["open"] for outage in outages),
    }


def screen_in_outage(tested_at, outage: dict[str, Any]) -> bool:
    """Inclusive alarm instant, exclusive calibration instant."""
    if tested_at is None:
        return False
    start = outage.get("started_at") or outage.get("tripped_at")
    end = outage.get("calibrated_at")
    if start is not None and tested_at < start:
        return False
    if end is not None and tested_at >= end:
        return False
    return True
