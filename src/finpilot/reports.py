"""Operational and financial figures. Everything here is a query, nothing is estimated."""

from collections import Counter
from datetime import date
from statistics import median
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finpilot.db import now_ms
from finpilot.models import Approval, Invoice, WorkflowRun
from finpilot.schemas import Disposition


def summary(session: Session, today: date) -> dict[str, Any]:
    rows = session.execute(
        select(Invoice, WorkflowRun).join(WorkflowRun, WorkflowRun.id == Invoice.run_id)
    ).all()
    posted = [inv for inv, _ in rows if inv.outcome == "posted"]
    touchless = [inv for inv in posted if inv.route == "auto_post"]
    decided = [inv for inv, _ in rows if inv.outcome != "open"]
    codes: Counter[str] = Counter()
    exposure: Counter[str] = Counter()
    for _, run in rows:
        for group in run.state.get("findings", {}).values():
            for f in group:
                if f["disposition"] != Disposition.INFO:
                    codes[f["code"]] += 1
                    exposure[f["code"]] += f["impact_paise"]

    buckets = {"Not due": 0, "1 to 30 days": 0, "31 to 60 days": 0, "Over 60 days": 0}
    for inv in posted:
        late = (today - date.fromisoformat(inv.due_date)).days if inv.due_date else 0
        key = (
            "Not due" if late <= 0 else "1 to 30 days" if late <= 30
            else "31 to 60 days" if late <= 60 else "Over 60 days"
        )  # fmt: skip
        buckets[key] += inv.total

    cycle = [run.updated_at - run.created_at for inv, run in rows if inv.outcome == "posted"]
    open_approvals = session.scalars(select(Approval).where(Approval.status == "open")).all()
    statuses = session.execute(
        select(WorkflowRun.status, func.count()).group_by(WorkflowRun.status)
    ).all()
    return {
        "invoices": len(rows),
        "posted": len(posted),
        "posted_value": sum(i.total for i in posted),
        "rejected": sum(i.outcome == "rejected" for i, _ in rows),
        "rejected_value": sum(i.total for i, _ in rows if i.outcome == "rejected"),
        "touchless_rate": len(touchless) / len(decided) if decided else None,
        "median_cycle_ms": median(cycle) if cycle else None,
        "waiting": len(open_approvals),
        "waiting_value": sum(a.amount for a in open_approvals),
        "overdue_approvals": sum(a.due_at < now_ms() for a in open_approvals),
        "findings": [
            {"code": c, "count": n, "impact": exposure[c]} for c, n in codes.most_common()
        ],
        "payables_ageing": buckets,
        "runs_by_status": {status: count for status, count in statuses},
    }


def vendor_scorecards(session: Session) -> list[dict[str, Any]]:
    """How often each vendor's invoices need a person, worst first."""
    rows = session.execute(select(Invoice).where(Invoice.vendor_id.is_not(None))).scalars().all()
    cards: dict[str, dict[str, Any]] = {}
    for inv in rows:
        assert inv.vendor_id is not None
        card = cards.setdefault(
            inv.vendor_id,
            {"vendor_id": inv.vendor_id, "name": inv.vendor_name, "invoices": 0, "exceptions": 0,
             "value": 0},
        )  # fmt: skip
        card["invoices"] += 1
        card["value"] += inv.total
        card["exceptions"] += inv.route not in (None, "auto_post")
    for card in cards.values():
        card["exception_rate"] = card["exceptions"] / card["invoices"]
    return sorted(cards.values(), key=lambda c: (-c["exception_rate"], -c["value"]))
