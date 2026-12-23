"""Tamper-evident audit trail.

Each event's hash covers its content and the previous event's hash, so editing, removing or
reordering any row breaks every hash after it. Events are written in the same transaction as
the change they describe: there is no action without its record, and no record of an action
that rolled back.
"""

import hashlib
import json
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from finpilot.db import now_ms
from finpilot.models import AuditEvent

GENESIS = "0" * 64
_PG_LOCK = 7_346_101  # any constant; serialises writers to the chain


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _hash(event: AuditEvent) -> str:
    return digest(
        [
            event.seq,
            event.at,
            event.actor,
            event.action,
            event.run_id,
            event.detail,
            event.prev_hash,
        ]
    )


def record(
    session: Session, actor: str, action: str, run_id: str | None = None, **detail: Any
) -> AuditEvent:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PG_LOCK})
    last = session.scalar(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))
    event = AuditEvent(
        seq=last.seq + 1 if last else 1,
        at=now_ms(),
        actor=actor,
        action=action,
        run_id=run_id,
        # Round-trip through JSON so the hash covers exactly what the database stores.
        detail=json.loads(canonical(detail)),
        prev_hash=last.hash if last else GENESIS,
    )
    event.hash = _hash(event)
    session.add(event)
    session.flush()
    return event


def verify(session: Session) -> dict[str, Any]:
    """Walk the chain. `head` can be stored elsewhere to detect truncation of the tail too."""
    prev, count = GENESIS, 0
    for event in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        count += 1
        if event.seq != count or event.prev_hash != prev or event.hash != _hash(event):
            return {"ok": False, "events": count, "broken_at": count, "head": prev}
        prev = event.hash
    return {"ok": True, "events": count, "broken_at": None, "head": prev}


def mask_account(account: str | None) -> str | None:
    return f"••••{account[-4:]}" if account else None
