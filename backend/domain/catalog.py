from fastapi import HTTPException
from sqlalchemy import and_, desc, select
from core.db import transaction
from domain.blend_tables import lines, tickets, zones
from domain.drift_tables import recalls
from domain.intake_tables import lots, screens


def lookup(conn, table, code, lock=False):
    query = select(table).where(table.c.code == code)
    if lock:
        query = query.with_for_update()
    item = conn.execute(query).mappings().first()
    if item is None:
        raise HTTPException(404, f"没有编号为 {code} 的记录")
    return dict(item)


def recent(table):
    with transaction() as conn:
        return [dict(r) for r in conn.execute(
            select(table).order_by(desc(table.c.code)).limit(100)).mappings()]


def screen_reports():
    with transaction() as conn:
        rows = [dict(r) for r in conn.execute(
            select(screens).order_by(desc(screens.c.code)).limit(100)).mappings()]
        recalled_codes = set(conn.execute(select(recalls.c.screen_code).distinct()).scalars().all())
        for row in rows:
            row["recalled"] = row["code"] in recalled_codes
            if row["recalled"]:
                row["recall_state"] = "recalled"
        return rows


def screen_for(conn, lot):
    record = conn.execute(select(screens).where(and_(
        screens.c.lot_code == lot["code"], screens.c.revision == lot["sieve_revision"]
    ))).mappings().first()
    if record is None:
        raise HTTPException(409, f"{lot['code']} 尚无当前筛分报告")
    return dict(record)


def ticket_lines(conn, code):
    query = select(lines).where(lines.c.ticket_code == code).order_by(lines.c.code)
    return [dict(row) for row in conn.execute(query).mappings()]


def detail(code):
    with transaction() as conn:
        ticket = lookup(conn, tickets, code)
        line_rows = ticket_lines(conn, code)
        recall_rows = [dict(row) for row in conn.execute(
            select(recalls).where(recalls.c.ticket_code == code).order_by(recalls.c.id)
        ).mappings()]
        recalled_keys = {(row["lot_code"], row["sample_revision"]) for row in recall_rows}
        for line in line_rows:
            line["recalled"] = (line.get("lot_code"), line.get("sample_revision")) in recalled_keys
        ticket["recalled"] = ticket.get("recall_state") == "recalled" or bool(recall_rows)
        return {"ticket": ticket, "lines": line_rows, "recalls": recall_rows}


def overview():
    with transaction() as conn:
        records = [dict(row) for row in conn.execute(
            select(lots).order_by(lots.c.code).limit(100)).mappings()]
        specs = [dict(row) for row in conn.execute(select(zones).order_by(zones.c.code)).mappings()]
        for lot in records:
            frozen = bool(lot.get("drift_hold"))
            lot["frozen"] = frozen
            lot["locked"] = frozen or bool(lot.get("reserved_g"))
            lot["held"] = frozen
            lot["issuance_blocked"] = frozen or lot.get("state") != "eligible"
            if frozen:
                lot["hold_state"] = "frozen"
                lot["freeze_state"] = "frozen"
                lot["lock_state"] = "locked"
                lot["status"] = "frozen"
        return {"lots": records, "zones": specs}
