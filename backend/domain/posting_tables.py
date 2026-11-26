from sqlalchemy import Column, DateTime, Integer, String, Table
from sqlalchemy.event import listens_for
from sqlalchemy import DDL

from core.db import metadata

# A single-row mutex used to order account-posting operations.  It makes the
# outcome of a late standard and a concurrent issue deterministic: whichever
# transaction posts first owns the resulting business state.
posting_gate = Table(
    "posting_gate", metadata,
    Column("id", Integer, primary_key=True),
)

posting_journal = Table(
    "posting_journal", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(24), nullable=False),
    Column("ref_code", String(64), nullable=False, default=""),
    Column("actor", String(80), nullable=False),
    Column("posted_at", DateTime, nullable=False),
)


@listens_for(posting_gate, "after_create")
def _seed_gate(target, connection, **_kwargs):
    connection.execute(DDL("INSERT INTO posting_gate (id) VALUES (1)"))
