from fastapi import HTTPException
from sqlalchemy import select

from core.audit import record
from core.db import transaction
from domain import drift
from domain.catalog import lookup
from domain.intake_tables import lots, screens
from domain.posting import enter_posting
from domain.rules import BINS, CONTAMINATION_LIMIT, LotState, SieveDecision, ZeroMode


def intake(form, user):
    with transaction() as conn:
        conn.execute(lots.insert().values(**form.model_dump(), available_g=form.gross_g))
        record(conn, user, f"intake:{form.code}")
        return lookup(conn, lots, form.code)


def decision(form):
    bins = [getattr(form, name + "_g") for name in BINS]
    if sum(bins) + form.foreign_g != 1000:
        raise HTTPException(422, "筛余三档和拣除杂物必须合计 1000 g")
    if form.foreign_g > CONTAMINATION_LIMIT:
        return SieveDecision.FOREIGN_MATERIAL
    if form.zero_mode == ZeroMode.STRUCTURAL:
        return SieveDecision.STRUCTURAL_ZERO if 0 in bins else SieveDecision.ZERO_DECLARATION
    if (0 in bins) != (form.zero_mode == ZeroMode.BELOW_LIMIT):
        return SieveDecision.ZERO_DECLARATION
    return SieveDecision.PASSED


def inspect(code, form, user):
    reason = decision(form)
    with transaction() as conn:
        enter_posting(conn, "sieve_report", user, code)
        lot = lookup(conn, lots, code, lock=True)
        if lot["reserved_g"] and not lot.get("drift_hold"):
            raise HTTPException(409, "已有称量单锁定此批次。请先完成或退订再复筛")

        machine_code = form.machine_code
        if machine_code is None and lot["sieve_revision"]:
            previous = conn.execute(select(screens).where(
                screens.c.lot_code == code,
                screens.c.revision == lot["sieve_revision"],
            )).mappings().first()
            if previous is not None:
                machine_code = previous["machine_code"]
        machine_code = machine_code or drift.DEFAULT_MACHINE
        tested_at = drift.parse_datetime(form.tested_at)

        version = lot["sieve_revision"] + 1
        screen_code = f"{code}-{version}"
        conn.execute(screens.insert().values(
            code=screen_code,
            lot_code=code,
            revision=version,
            **{f"{name}_g": getattr(form, name + "_g") for name in BINS},
            foreign_g=form.foreign_g,
            zero_mode=form.zero_mode,
            decision=reason,
            chemist=user["sub"],
            machine_code=machine_code,
            tested_at=tested_at,
            original_decision=reason,
        ))
        new_state = LotState.ELIGIBLE if reason == SieveDecision.PASSED else LotState.QUARANTINED
        conn.execute(lots.update().where(lots.c.code == code).values(
            sieve_revision=version,
            state=new_state,
        ))
        drift.ensure_machine(conn, machine_code, user)
        judgement = drift.rejudge_machine(conn, machine_code, user)
        stored_report = lookup(conn, screens, screen_code)
        stored_lot = lookup(conn, lots, code, lock=True)
        record(conn, user, f"sieve:{screen_code}:{stored_report['decision']}")
        return {
            "state": stored_lot["state"],
            "hold_state": "frozen" if stored_lot.get("drift_hold") else None,
            "frozen": bool(stored_lot.get("drift_hold")),
            "report": stored_report,
            "drift": {
                "outages": judgement["outages"],
                "affected_lot_codes": judgement["affected_lot_codes"],
                "recalls": judgement["recalls"],
            },
        }
