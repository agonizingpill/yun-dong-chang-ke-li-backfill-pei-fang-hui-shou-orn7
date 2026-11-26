from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, select

from core.audit import record
from core.db import transaction
from domain import cusum
from domain.blend_tables import lines, tickets
from domain.catalog import lookup
from domain.cusum import CUSUM_BINS, judge_shift, screen_in_outage
from domain.drift_tables import calibrations, recalls, sieve_machines, standards
from domain.intake_tables import lots, screens
from domain.posting import enter_posting
from domain.posting_tables import posting_journal
from domain.rules import LotState

DEFAULT_MACHINE = "SIEVE-1"
DEFAULT_SHIFT = "DEFAULT"


def now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_datetime(value: Any, *, default: datetime | None = None) -> datetime:
    if value is None or value == "":
        return default if default is not None else now_naive()
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value) / 1000 if value > 10_000_000_000 else float(value)
        parsed = datetime.fromtimestamp(seconds, tz=timezone.utc).replace(tzinfo=None)
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise HTTPException(422, f"时间格式无效：{value}") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def pick(payload: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in payload and payload[name] not in (None, ""):
            return payload[name]
    return None


def _as_float(value: Any, label: str) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        return float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, f"{label} 必须是数字克数") from exc


def _container(payload: dict[str, Any], *names: str) -> Any:
    value = pick(payload, *names)
    return value if isinstance(value, (dict, list)) else None


def _group_value(group: Any, bin_name: str, kind: str) -> Any:
    if isinstance(group, list):
        index = CUSUM_BINS.index(bin_name)
        return group[index] if index < len(group) else None
    if not isinstance(group, dict):
        return None
    candidates = (
        f"{bin_name}_{kind}_g",
        f"{kind}_{bin_name}_g",
        f"{bin_name}_g",
        f"{bin_name}_{kind}",
        f"{kind}_{bin_name}",
        bin_name,
    )
    return pick(group, *candidates)


def normalize_standard(payload: dict[str, Any], path_machine: str | None = None) -> dict[str, Any]:
    machine = pick(
        payload, "machine_code", "machineCode", "machine_id", "machineId", "machine",
        "sieve_machine", "sieve_code", "sieve_id", "device_code",
    ) or path_machine or DEFAULT_MACHINE
    shift = pick(payload, "shift_code", "shiftCode", "shift_id", "shift", "team", "class_code", "banci") or DEFAULT_SHIFT
    measured_at = parse_datetime(pick(
        payload, "measured_at", "measuredAt", "measurement_at", "measurement_time", "measured_time",
        "recorded_at", "recorded_time", "actual_at", "actual_time",
        "occurred_at", "timestamp", "time", "at",
    ))

    actual_group = _container(payload, "actual_g", "actual_grams", "actual", "measured_g", "measured")
    nominal_group = _container(payload, "nominal_g", "nominal_grams", "nominal", "target_g", "target", "standard")
    error_group = _container(payload, "errors_g", "error_g", "errors", "error")

    bin_raw = pick(payload, "bin", "bin_name", "fraction", "grade", "sieve_bin", "slot")
    if bin_raw:
        bin_key = str(bin_raw).strip().lower().removesuffix("_g")
        bin_aliases = {
            "fine": "fine", "f": "fine", "细": "fine", "细粒": "fine", "细档": "fine",
            "medium": "medium", "m": "medium", "mid": "medium", "中": "medium", "中粒": "medium", "中档": "medium",
            "coarse": "coarse", "c": "coarse", "粗": "coarse", "粗粒": "coarse", "粗档": "coarse",
        }
        bin_name = bin_aliases.get(bin_key)
        if bin_name is None:
            raise HTTPException(422, f"未知粒径档：{bin_raw}")
        actual = pick(payload, f"{bin_name}_actual_g", f"actual_{bin_name}_g", f"{bin_name}_measured_g",
                      "actual_g", "actual_grams", "actual", "measured_g", "measured")
        nominal = pick(payload, f"{bin_name}_nominal_g", f"nominal_{bin_name}_g", f"{bin_name}_target_g",
                       "nominal_g", "nominal_grams", "nominal", "target_g", "target")
        error = pick(payload, f"{bin_name}_error_g", f"error_{bin_name}_g", "error_g", "errors", "error")
        values = {f"{name}_{kind}_g": None for name in CUSUM_BINS for kind in ("actual", "nominal", "error")}
        if actual is None or nominal is None:
            if error is None:
                raise HTTPException(422, f"缺少 {bin_name} 档标样实测、标称或误差克数")
            error_value = _as_float(error, f"{bin_name} 误差")
            nominal_value = 0.0 if error_value >= 0 else -error_value
            actual_value = nominal_value + error_value
        else:
            actual_value = _as_float(actual, f"{bin_name} 实测克数")
            nominal_value = _as_float(nominal, f"{bin_name} 标称克数")
            if actual_value < 0 or nominal_value < 0:
                raise HTTPException(422, "标样克数不能为负")
            error_value = actual_value - nominal_value
        values[f"{bin_name}_actual_g"] = actual_value
        values[f"{bin_name}_nominal_g"] = nominal_value
        values[f"{bin_name}_error_g"] = error_value
        return {
            "machine_code": str(machine)[:32],
            "shift_code": str(shift)[:40],
            "measured_at": measured_at,
            "bin_name": bin_name,
            **values,
        }

    values: dict[str, float] = {}
    for bin_name in CUSUM_BINS:
        bin_object = payload.get(bin_name)
        bin_object = bin_object if isinstance(bin_object, dict) else {}
        actual = pick(
            payload,
            f"{bin_name}_actual_g", f"actual_{bin_name}_g",
            f"{bin_name}_measured_g", f"measured_{bin_name}_g",
            f"{bin_name}_actual", f"actual_{bin_name}",
        )
        nominal = pick(
            payload,
            f"{bin_name}_nominal_g", f"nominal_{bin_name}_g",
            f"{bin_name}_target_g", f"target_{bin_name}_g",
            f"{bin_name}_standard_g", f"{bin_name}_nominal", f"nominal_{bin_name}",
        )
        error = pick(
            payload,
            f"{bin_name}_error_g", f"error_{bin_name}_g",
            f"{bin_name}_deviation_g", f"{bin_name}_error", f"error_{bin_name}",
        )
        if actual is None and bin_object:
            actual = pick(bin_object, "actual_g", "measured_g", "actual", "measured")
        if nominal is None and bin_object:
            nominal = pick(bin_object, "nominal_g", "target_g", "nominal", "target")
        if error is None and bin_object:
            error = pick(bin_object, "error_g", "error", "deviation_g")
        if actual is None and actual_group is not None:
            actual = _group_value(actual_group, bin_name, "actual")
        if nominal is None and nominal_group is not None:
            nominal = _group_value(nominal_group, bin_name, "nominal")
        if error is None and error_group is not None:
            error = _group_value(error_group, bin_name, "error")

        if actual is None or nominal is None:
            if error is not None:
                # Numerical callers may record deviations directly.  Persist a
                # non-negative synthetic nominal/actual pair with the same error.
                error_value = _as_float(error, f"{bin_name} 误差")
                nominal_value = 0.0 if error_value >= 0 else -error_value
                actual_value = nominal_value + error_value
            else:
                raise HTTPException(422, f"缺少 {bin_name} 档标样实测或标称克数")
        else:
            actual_value = _as_float(actual, f"{bin_name} 实测克数")
            nominal_value = _as_float(nominal, f"{bin_name} 标称克数")
            if actual_value < 0 or nominal_value < 0:
                raise HTTPException(422, "标样克数不能为负")
            error_value = actual_value - nominal_value

        values[f"{bin_name}_actual_g"] = actual_value
        values[f"{bin_name}_nominal_g"] = nominal_value
        values[f"{bin_name}_error_g"] = error_value

    return {
        "machine_code": str(machine)[:32],
        "shift_code": str(shift)[:40],
        "measured_at": measured_at,
        **values,
    }


def normalize_calibration(payload: dict[str, Any] | None, path_machine: str | None = None) -> dict[str, Any]:
    payload = payload or {}
    machine = pick(payload, "machine_code", "machineCode", "machine_id", "machine", "sieve_machine", "sieve_id") or path_machine or DEFAULT_MACHINE
    shift = pick(payload, "shift_code", "shiftCode", "shift_id", "shift", "team", "class_code") or DEFAULT_SHIFT
    calibrated_at = parse_datetime(pick(
        payload, "calibrated_at", "calibratedAt", "calibration_time", "reset_at", "at", "timestamp", "time"
    ))
    note = pick(payload, "note", "memo", "comment") or ""
    return {
        "machine_code": str(machine)[:32],
        "shift_code": str(shift)[:40],
        "calibrated_at": calibrated_at,
        "note": str(note)[:200],
    }


def ensure_machine(conn, code: str, user, label: str | None = None):
    existing = conn.execute(select(sieve_machines).where(sieve_machines.c.code == code)).mappings().first()
    if existing is None:
        conn.execute(sieve_machines.insert().values(
            code=code,
            label=(label or code)[:80],
            created_by=user["sub"],
            created_at=now_naive(),
        ))


def _standard_judgement_row(row) -> dict[str, Any]:
    item = dict(row)
    item["errors"] = {bin_name: item[f"{bin_name}_error_g"] for bin_name in CUSUM_BINS}
    return item


def _screen_decided_state(screen: dict[str, Any] | None) -> str:
    if not screen:
        return LotState.AWAITING
    return LotState.ELIGIBLE if screen["decision"] == "passed" else LotState.QUARANTINED


def rejudge_machine(conn, machine_code: str, user=None) -> dict[str, Any]:
    standard_rows = [_standard_judgement_row(row) for row in conn.execute(
        select(standards).where(standards.c.machine_code == machine_code)
        .order_by(standards.c.measured_at, standards.c.id)
    ).mappings()]
    calibration_rows = [dict(row) for row in conn.execute(
        select(calibrations).where(calibrations.c.machine_code == machine_code)
        .order_by(calibrations.c.calibrated_at, calibrations.c.id)
    ).mappings()]

    shifts = sorted({row["shift_code"] for row in standard_rows} |
                    {row["shift_code"] for row in calibration_rows})
    verdicts = []
    outages: list[dict[str, Any]] = []
    for shift_code in shifts:
        verdict = judge_shift(
            [row for row in standard_rows if row["shift_code"] == shift_code],
            [row for row in calibration_rows if row["shift_code"] == shift_code],
            shift_code=shift_code,
            machine_code=machine_code,
        )
        # Segment standards contain DB rows and are useful in API responses.
        verdicts.append(verdict)
        outages.extend(verdict["outages"])

    affected_lot_codes, voided_keys = reconcile_screens(conn, machine_code, outages)
    recall_rows = sync_recalls(conn, machine_code)
    affected_lot_rows = [lookup(conn, lots, code) for code in affected_lot_codes]
    return {
        "machine_code": machine_code,
        "shifts": verdicts,
        "outages": outages,
        "affected_lot_codes": affected_lot_codes,
        "affected_lots": affected_lot_rows,
        "affected_batches": affected_lot_codes,
        "lot_codes": affected_lot_codes,
        "voided_screens": voided_keys,
        "recalls": recall_rows,
    }


def reconcile_screens(conn, machine_code: str, outages: list[dict[str, Any]]):
    rows = [dict(row) for row in conn.execute(
        select(screens).where(screens.c.machine_code == machine_code).order_by(screens.c.code)
    ).mappings()]
    voided_keys: list[dict[str, Any]] = []
    touched_lots: set[str] = set()
    stamp = now_naive()

    for screen_row in rows:
        tested_at = screen_row.get("tested_at")
        outage = next((item for item in outages if screen_in_outage(tested_at, item)), None)
        touched_lots.add(screen_row["lot_code"])

        if outage is not None:
            reason = outage["reason"]
            if not screen_row["voided"]:
                original = screen_row.get("original_decision") or screen_row["decision"]
                conn.execute(screens.update().where(screens.c.code == screen_row["code"]).values(
                    voided=True,
                    decision="void",
                    original_decision=original,
                    void_reason=reason,
                ))
            elif screen_row.get("void_reason") != reason:
                conn.execute(screens.update().where(screens.c.code == screen_row["code"]).values(
                    void_reason=reason,
                ))
            voided_keys.append({
                "screen_code": screen_row["code"],
                "lot_code": screen_row["lot_code"],
                "revision": screen_row["revision"],
                "reason": reason,
            })
        elif screen_row["voided"]:
            restored = screen_row.get("original_decision") or "passed"
            conn.execute(screens.update().where(screens.c.code == screen_row["code"]).values(
                voided=False,
                decision=restored,
                void_reason=None,
                original_decision=None,
            ))

    affected_lot_codes: list[str] = []
    for lot_code in sorted(touched_lots):
        lot = lookup(conn, lots, lot_code, lock=True)
        current = conn.execute(select(screens).where(and_(
            screens.c.lot_code == lot_code,
            screens.c.revision == lot["sieve_revision"],
        ))).mappings().first()
        current = dict(current) if current is not None else None

        if current is not None and current["voided"]:
            reason = current.get("void_reason") or "sieve_drift_outage"
            conn.execute(lots.update().where(lots.c.code == lot_code).values(
                state=LotState.QUARANTINED,
                drift_hold=True,
                hold_reason=reason,
                held_at=lot.get("held_at") or stamp,
            ))
            affected_lot_codes.append(lot_code)
        elif lot.get("drift_hold"):
            next_state = _screen_decided_state(current)
            conn.execute(lots.update().where(lots.c.code == lot_code).values(
                state=next_state,
                drift_hold=False,
                hold_reason=None,
                held_at=None,
            ))

    return sorted(set(affected_lot_codes)), voided_keys


def sync_recalls(conn, machine_code: str) -> list[dict[str, Any]]:
    query = (
        select(
            lines.c.ticket_code,
            lines.c.lot_code,
            lines.c.sample_revision,
            screens.c.code.label("screen_code"),
            screens.c.void_reason,
        )
        .select_from(lines)
        .join(tickets, tickets.c.code == lines.c.ticket_code)
        .join(screens, and_(
            screens.c.lot_code == lines.c.lot_code,
            screens.c.revision == lines.c.sample_revision,
        ))
        .where(and_(
            screens.c.machine_code == machine_code,
            screens.c.voided == True,  # noqa: E712 - SQLAlchemy boolean expression
            tickets.c.state == "released",
            lines.c.lot_code.is_not(None),
        ))
    )
    affected = [dict(row) for row in conn.execute(query).mappings()]
    result_rows: list[dict[str, Any]] = []
    stamp = now_naive()
    for row in affected:
        existing = conn.execute(select(recalls).where(and_(
            recalls.c.ticket_code == row["ticket_code"],
            recalls.c.lot_code == row["lot_code"],
            recalls.c.sample_revision == row["sample_revision"],
        ))).mappings().first()
        if existing is None:
            conn.execute(recalls.insert().values(
                ticket_code=row["ticket_code"],
                lot_code=row["lot_code"],
                sample_revision=row["sample_revision"],
                screen_code=row["screen_code"],
                machine_code=machine_code,
                reason=row.get("void_reason") or "sieve_version_void",
                created_at=stamp,
            ))
        conn.execute(tickets.update().where(tickets.c.code == row["ticket_code"]).values(
            recall_state="recalled",
        ))
        stored = conn.execute(select(recalls).where(and_(
            recalls.c.ticket_code == row["ticket_code"],
            recalls.c.lot_code == row["lot_code"],
            recalls.c.sample_revision == row["sample_revision"],
        ))).mappings().first()
        if stored is not None:
            result_rows.append(dict(stored))
    return result_rows


def create_machine(payload: dict[str, Any], user):
    code = pick(payload, "code", "machine_code", "machine") or DEFAULT_MACHINE
    label = pick(payload, "label", "name", "machine_label") or code
    with transaction() as conn:
        ensure_machine(conn, str(code)[:32], user, str(label)[:80])
        record(conn, user, f"sieve.machine:{code}")
        return lookup(conn, sieve_machines, str(code)[:32])


def record_standard(payload: dict[str, Any], user, path_machine: str | None = None):
    data = normalize_standard(payload, path_machine)
    with transaction() as conn:
        seq = enter_posting(conn, "sieve_standard", user, data["machine_code"])
        code = f"STD-{seq:06d}"
        stamp = now_naive()
        ensure_machine(conn, data["machine_code"], user, pick(payload, "label", "machine_label"))
        conn.execute(standards.insert().values(
            code=code,
            posting_seq=seq,
            posted_at=stamp,
            late=data["measured_at"] < stamp,
            actor=user["sub"],
            **data,
        ))
        conn.execute(posting_journal.update().where(posting_journal.c.id == seq).values(ref_code=code))
        calibration_flag = pick(payload, "calibrated", "is_calibration", "calibration_done", "reset", "reset_cusum")
        if isinstance(calibration_flag, str):
            calibration_flag = calibration_flag.strip().lower() in ("1", "true", "yes", "y", "是")
        if calibration_flag is True:
            conn.execute(calibrations.insert().values(
                code=f"CAL-{seq:06d}",
                posting_seq=seq,
                machine_code=data["machine_code"],
                shift_code=data["shift_code"],
                calibrated_at=data["measured_at"],
                posted_at=stamp,
                note=pick(payload, "calibration_note", "note") or "随标样校准",
                actor=user["sub"],
            ))
        verdict = rejudge_machine(conn, data["machine_code"], user)
        record(conn, user, f"sieve.standard:{code}")
        standard = lookup(conn, standards, code)
        return {
            **standard,
            "standard": standard,
            "posting_seq": seq,
            "cusum": verdict,
            "judgement": verdict,
            "rejudgement": verdict,
            "outages": verdict["outages"],
            "affected_lot_codes": verdict["affected_lot_codes"],
            "affected_lots": verdict["affected_lots"],
            "affected": verdict["affected_lot_codes"],
            "lot_codes": verdict["lot_codes"],
            "recalls": verdict["recalls"],
        }


def record_calibration(payload: dict[str, Any] | None, user, path_machine: str | None = None):
    data = normalize_calibration(payload, path_machine)
    with transaction() as conn:
        seq = enter_posting(conn, "sieve_calibration", user, data["machine_code"])
        code = f"CAL-{seq:06d}"
        ensure_machine(conn, data["machine_code"], user)
        conn.execute(calibrations.insert().values(
            code=code,
            posting_seq=seq,
            posted_at=now_naive(),
            actor=user["sub"],
            **data,
        ))
        verdict = rejudge_machine(conn, data["machine_code"], user)
        record(conn, user, f"sieve.calibrate:{code}")
        calibration = lookup(conn, calibrations, code)
        return {
            **calibration,
            "calibration": calibration,
            "posting_seq": seq,
            "cusum": verdict,
            "judgement": verdict,
            "outages": verdict["outages"],
            "affected_lot_codes": verdict["affected_lot_codes"],
            "affected_lots": verdict["affected_lots"],
            "lot_codes": verdict["lot_codes"],
            "recalls": verdict["recalls"],
        }


def rejudge(payload: dict[str, Any] | None, user):
    payload = payload or {}
    machine_code = pick(payload, "machine_code", "machine", "sieve_machine") or DEFAULT_MACHINE
    with transaction() as conn:
        seq = enter_posting(conn, "sieve_rejudge", user, machine_code)
        verdict = rejudge_machine(conn, machine_code, user)
        record(conn, user, f"sieve.rejudge:{machine_code}:{seq}")
        return {"posting_seq": seq, **verdict}


def build_overview(conn, machine_code: str | None = None) -> dict[str, Any]:
    machine_query = select(sieve_machines).order_by(sieve_machines.c.code)
    standard_query = select(standards).order_by(standards.c.measured_at, standards.c.id).limit(1000)
    calibration_query = select(calibrations).order_by(calibrations.c.calibrated_at, calibrations.c.id).limit(1000)
    recall_query = select(recalls).order_by(recalls.c.id.desc()).limit(200)
    lot_query = select(lots).where(lots.c.drift_hold == True).order_by(lots.c.code)  # noqa: E712

    if machine_code:
        machine_query = machine_query.where(sieve_machines.c.code == machine_code)
        standard_query = standard_query.where(standards.c.machine_code == machine_code)
        calibration_query = calibration_query.where(calibrations.c.machine_code == machine_code)
        recall_query = recall_query.where(recalls.c.machine_code == machine_code)

    machine_rows = [dict(row) for row in conn.execute(machine_query).mappings()]
    standard_rows = [_standard_judgement_row(row) for row in conn.execute(standard_query).mappings()]
    calibration_rows = [dict(row) for row in conn.execute(calibration_query).mappings()]
    recall_rows = [dict(row) for row in conn.execute(recall_query).mappings()]
    held_lots = [dict(row) for row in conn.execute(lot_query).mappings()]
    for lot in held_lots:
        lot["frozen"] = True
        lot["locked"] = True
        lot["held"] = True
        lot["hold_state"] = "frozen"
        lot["freeze_state"] = "frozen"
        lot["lock_state"] = "locked"
        lot["status"] = "frozen"

    outages = []
    shifts = sorted({(row["machine_code"], row["shift_code"]) for row in standard_rows} |
                    {(row["machine_code"], row["shift_code"]) for row in calibration_rows})
    verdicts = []
    for machine, shift in shifts:
        verdict = judge_shift(
            [row for row in standard_rows if row["machine_code"] == machine and row["shift_code"] == shift],
            [row for row in calibration_rows if row["machine_code"] == machine and row["shift_code"] == shift],
            machine_code=machine,
            shift_code=shift,
        )
        verdicts.append(verdict)
        outages.extend(verdict["outages"])

    known = {row["code"] for row in machine_rows}
    for code in sorted({row["machine_code"] for row in standard_rows + calibration_rows} - known):
        machine_rows.append({"code": code, "label": code})

    open_machines = {outage["machine_code"] for outage in outages if outage.get("open")}
    for machine in machine_rows:
        stopped = machine["code"] in open_machines
        machine["stopped"] = stopped
        machine["state"] = "stopped" if stopped else "running"
        machine["active_outage_count"] = sum(
            1 for outage in outages
            if outage["machine_code"] == machine["code"] and outage.get("open")
        )

    return {
        "machines": sorted(machine_rows, key=lambda row: row["code"]),
        "standards": standard_rows,
        "calibrations": calibration_rows,
        "shifts": verdicts,
        "outages": outages,
        "recalls": recall_rows,
        "held_lots": held_lots,
        "affected_lot_codes": [row["code"] for row in held_lots],
        "constants": {"allowance_g": cusum.ALLOWANCE_G, "trip_limit_g": cusum.TRIP_LIMIT_G},
    }


def overview(machine_code: str | None = None):
    with transaction() as conn:
        return build_overview(conn, machine_code)
