from datetime import datetime, timezone

from sqlalchemy import select

from domain.posting_tables import posting_gate, posting_journal

GATE_ID = 1


def enter_posting(conn, kind: str, user, ref_code: str = "") -> int:
    """Serialize a business posting and assign its global posting sequence."""
    gate = conn.execute(
        select(posting_gate.c.id).where(posting_gate.c.id == GATE_ID).with_for_update()
    ).first()
    if gate is None:
        # Normally created and seeded by metadata.create_all/startup.  This
        # fallback keeps direct domain use against a created schema working.
        conn.execute(posting_gate.insert().values(id=GATE_ID))
    result = conn.execute(posting_journal.insert().values(
        kind=kind,
        ref_code=ref_code or "",
        actor=user["sub"] if isinstance(user, dict) else str(user),
        posted_at=datetime.now(timezone.utc).replace(tzinfo=None),
    ))
    return int(result.inserted_primary_key[0])
