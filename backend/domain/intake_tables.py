from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Table, UniqueConstraint
from core.db import metadata


def _utc_now_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)

lots = Table(
    "reclaimed_lots", metadata,
    Column("code", String(24), primary_key=True),
    Column("donor_surface", String(64), nullable=False),
    Column("family", String(20), nullable=False),
    Column("gross_g", Integer, nullable=False),
    Column("available_g", Integer, nullable=False),
    Column("reserved_g", Integer, nullable=False, default=0),
    Column("state", String(20), nullable=False, default="awaiting"),
    Column("sieve_revision", Integer, nullable=False, default=0),
    # Drift holds are deliberately separate from quality state.  A drift-held
    # lot remains persisted as quarantined for the existing state checks,
    # while drift_hold records why it is frozen and must be re-screened.
    Column("drift_hold", Boolean, nullable=False, default=False, server_default="0"),
    Column("hold_reason", String(200)),
    Column("held_at", DateTime),
    CheckConstraint("gross_g >= available_g AND available_g >= reserved_g AND reserved_g >= 0"),
    CheckConstraint("state IN ('awaiting','eligible','quarantined')"),
    CheckConstraint("family IN ('epdm','tpe')"),
)

screens = Table(
    "sieve_reports", metadata,
    Column("code", String(30), primary_key=True),
    Column("lot_code", String(24), ForeignKey("reclaimed_lots.code"), nullable=False, index=True),
    Column("revision", Integer, nullable=False),
    Column("fine_g", Integer, nullable=False),
    Column("medium_g", Integer, nullable=False),
    Column("coarse_g", Integer, nullable=False),
    Column("foreign_g", Integer, nullable=False),
    Column("zero_mode", String(20), nullable=False),
    Column("decision", String(24), nullable=False),
    Column("chemist", String(80), nullable=False),
    Column("machine_code", String(32), nullable=False, default="SIEVE-1", server_default="SIEVE-1"),
    Column("tested_at", DateTime, default=_utc_now_naive),
    Column("voided", Boolean, nullable=False, default=False, server_default="0"),
    Column("original_decision", String(24)),
    Column("void_reason", String(200)),
    UniqueConstraint("lot_code", "revision"),
    CheckConstraint("fine_g + medium_g + coarse_g + foreign_g = 1000"),
    CheckConstraint("fine_g >= 0 AND medium_g >= 0 AND coarse_g >= 0 AND foreign_g >= 0"),
    CheckConstraint("zero_mode IN ('none','below_limit','structural')"),
)
