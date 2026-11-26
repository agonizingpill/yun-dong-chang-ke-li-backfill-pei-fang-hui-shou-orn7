from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Integer, String, Table, UniqueConstraint

from core.db import metadata

sieve_machines = Table(
    "sieve_machines", metadata,
    Column("code", String(32), primary_key=True),
    Column("label", String(80), nullable=False, default=""),
    Column("created_by", String(80), nullable=False),
    Column("created_at", DateTime, nullable=False),
)

standards = Table(
    "sieve_standards", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("code", String(40), nullable=False, unique=True),
    Column("posting_seq", Integer, nullable=False, unique=True),
    Column("machine_code", String(32), nullable=False, index=True),
    Column("shift_code", String(40), nullable=False, index=True),
    Column("measured_at", DateTime, nullable=False, index=True),
    Column("posted_at", DateTime, nullable=False),
    Column("bin_name", String(12), index=True),
    Column("fine_actual_g", Float),
    Column("medium_actual_g", Float),
    Column("coarse_actual_g", Float),
    Column("fine_nominal_g", Float),
    Column("medium_nominal_g", Float),
    Column("coarse_nominal_g", Float),
    Column("fine_error_g", Float),
    Column("medium_error_g", Float),
    Column("coarse_error_g", Float),
    Column("late", Boolean, nullable=False, default=False),
    Column("actor", String(80), nullable=False),
    CheckConstraint("fine_actual_g >= 0 AND medium_actual_g >= 0 AND coarse_actual_g >= 0"),
    CheckConstraint("fine_nominal_g >= 0 AND medium_nominal_g >= 0 AND coarse_nominal_g >= 0"),
)

calibrations = Table(
    "sieve_calibrations", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("code", String(40), nullable=False, unique=True),
    Column("posting_seq", Integer, nullable=False, unique=True),
    Column("machine_code", String(32), nullable=False, index=True),
    Column("shift_code", String(40), nullable=False, index=True),
    Column("calibrated_at", DateTime, nullable=False, index=True),
    Column("posted_at", DateTime, nullable=False),
    Column("note", String(200), nullable=False, default=""),
    Column("actor", String(80), nullable=False),
)

recalls = Table(
    "sieve_recalls", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ticket_code", String(24), ForeignKey("refill_tickets.code"), nullable=False, index=True),
    Column("lot_code", String(24), ForeignKey("reclaimed_lots.code"), nullable=False, index=True),
    Column("sample_revision", Integer, nullable=False),
    Column("screen_code", String(30), nullable=False),
    Column("machine_code", String(32), nullable=False, index=True),
    Column("reason", String(200), nullable=False),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("ticket_code", "lot_code", "sample_revision", name="uq_recall_ticket_lot_revision"),
)
