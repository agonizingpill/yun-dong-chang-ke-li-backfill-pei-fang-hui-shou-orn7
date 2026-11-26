from sqlalchemy import inspect, text

from core.db import engine

# metadata.create_all creates missing tables but does not alter pre-existing
# demo tables.  These additive columns let a docker volume from the initial
# snapshot keep working without introducing a full migration framework.
ADD_COLUMNS = {
    "reclaimed_lots": (
        ("drift_hold", "BOOLEAN NOT NULL DEFAULT 0"),
        ("hold_reason", "VARCHAR(200)"),
        ("held_at", "DATETIME"),
    ),
    "sieve_reports": (
        ("machine_code", "VARCHAR(32) NOT NULL DEFAULT 'SIEVE-1'"),
        ("tested_at", "DATETIME"),
        ("voided", "BOOLEAN NOT NULL DEFAULT 0"),
        ("original_decision", "VARCHAR(24)"),
        ("void_reason", "VARCHAR(200)"),
    ),
    "refill_tickets": (
        ("recall_state", "VARCHAR(20)"),
    ),
}


def upgrade():
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in ADD_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table)}
            for name, definition in columns:
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))
        if "sieve_reports" in existing_tables:
            conn.execute(text(
                "UPDATE sieve_reports SET tested_at = CURRENT_TIMESTAMP WHERE tested_at IS NULL"
            ))
