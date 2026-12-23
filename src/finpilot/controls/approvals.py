"""Human decisions: approve, reject, correct, recheck, retry.

Every rule about who may do what is enforced here, on the server, whatever the UI shows.
"""

from datetime import date
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from finpilot import audit
from finpilot.controls.policy import Policy
from finpilot.models import Approval, ApprovalVote, Invoice, WorkflowRun
from finpilot.money import to_paise
from finpilot.schemas import ExtractedInvoice
from finpilot.security import APPROVAL_RANK, APPROVE, OVERRIDE, SUBMIT, Principal
from finpilot.workflow.engine import FAILED, REJECTED, WAITING, Engine

CORRECTABLE = {
    "supplier_gstin", "buyer_gstin", "number", "invoice_date", "po_number", "place_of_supply",
    "irn", "total",
}  # fmt: skip


class NotAllowed(Exception):
    """The person may not do this."""


class NotPossible(Exception):
    """The record is not in a state where this makes sense."""


def blockers(approval: Approval, run: WorkflowRun, who: Principal, voted: bool) -> str | None:
    """Why this person cannot act on this approval, or None if they can."""
    if not who.can(APPROVE):
        return "Your role cannot approve"
    if APPROVAL_RANK.get(who.role, 0) < APPROVAL_RANK[approval.required_role]:
        return f"Needs a {approval.required_role}"
    if approval.mode == "override" and not who.can(OVERRIDE):
        return "Only a controller can override a hold"
    if who.username == run.created_by or who.username in run.state.get("editors", []):
        return "You submitted or edited this item, so someone else must decide"
    return "You have already voted" if voted else None


def decide(
    session: Session,
    engine: Engine,
    policy: Policy,
    approval_id: str,
    who: Principal,
    decision: Literal["approve", "reject"],
    comment: str,
) -> Approval:
    approval = session.get(Approval, approval_id, with_for_update=True)
    if approval is None:
        raise NotPossible("No such approval")
    run = session.get(WorkflowRun, approval.run_id, with_for_update=True)
    assert run is not None
    if approval.status != "open" or run.status != WAITING:
        raise NotPossible("This item has already been decided")
    votes = session.scalars(
        select(ApprovalVote).where(ApprovalVote.approval_id == approval.id)
    ).all()
    if why := blockers(approval, run, who, any(v.username == who.username for v in votes)):
        raise NotAllowed(why)

    comment = comment.strip()
    if decision == "approve":
        if approval.mode == "fix":
            raise NotPossible("This cannot be approved as it stands. Correct it, or reject it")
        needed = policy.approvals.override_comment_min_chars
        if approval.mode == "override" and len(comment) < needed:
            raise NotPossible(f"Explain the override in at least {needed} characters")
    elif not comment:
        raise NotPossible("Give a reason for rejecting")

    session.add(
        ApprovalVote(
            approval_id=approval.id, username=who.username, decision=decision, comment=comment
        )
    )
    audit.record(
        session, who.username, f"approval.{decision}", run.id, approval=approval.id,
        mode=approval.mode, digest=approval.payload_digest, comment=comment,
    )  # fmt: skip
    if decision == "reject":
        approval.status = "rejected"
        run.status = REJECTED
        if invoice := session.get(Invoice, run.id):
            invoice.outcome = "rejected"
        audit.record(session, who.username, "run.rejected", run.id)
    else:
        approvers = [v.username for v in votes] + [who.username]
        if len(approvers) >= approval.required_count:
            approval.status = "approved"
            engine.resume(run, approval={"digest": approval.payload_digest, "by": approvers})
    return approval


def recheck(
    session: Session, engine: Engine, run_id: str, who: Principal, corrections: dict[str, Any]
) -> WorkflowRun:
    """Run the checks again, for example after goods arrive, with optional corrected fields.

    Only a waiting run can go back. Once posting has been attempted the outcome in the ERP may
    be unknown, and only `retry`, which repeats the same idempotency key, is safe.
    """
    if not (who.can(SUBMIT) or who.can(APPROVE)):
        raise NotAllowed("Your role cannot change invoices")
    run = session.get(WorkflowRun, run_id, with_for_update=True)
    if run is None or run.kind != "invoice" or run.status != WAITING:
        raise NotPossible("Only an invoice waiting for a decision can be rechecked")
    if unknown := set(corrections) - CORRECTABLE:
        raise NotPossible(f"These fields cannot be corrected: {', '.join(sorted(unknown))}")
    before = run.state["invoice"]
    changes = {}
    for name, value in corrections.items():
        text = str(value).strip()
        try:
            if name == "invoice_date":
                parsed: Any = date.fromisoformat(text).isoformat()
            else:
                parsed = to_paise(text) if name == "total" else text.upper()
                if name == "irn":
                    parsed = text.lower()
        except ValueError as exc:
            raise NotPossible(f"{name.replace('_', ' ')} is not valid") from exc
        if not text:
            raise NotPossible(f"{name.replace('_', ' ')} is empty")
        if parsed != before.get(name):
            changes[name] = {"from": before.get(name), "to": parsed}
    if changes:
        invoice = {**before, **{k: c["to"] for k, c in changes.items()}}
        editors = sorted({*run.state.get("editors", []), who.username})
        findings = run.state.get("findings", {})
        # A person has now read the fields, so the reading findings they fixed are settled.
        kept = [
            f
            for f in findings.get("read", [])
            if f["code"] not in ("EXTRACTION_INCOMPLETE", "LOW_CONFIDENCE")
        ]
        if missing := _still_missing(invoice):
            raise NotPossible(f"Still missing: {', '.join(missing)}")
        run.state = {
            **run.state, "invoice": invoice, "editors": editors,
            "findings": {**findings, "read": kept},
        }  # fmt: skip
    audit.record(session, who.username, "run.recheck", run.id, changes=changes)
    engine.rewind(session, run, "vendor")
    return run


def _still_missing(invoice: dict[str, Any]) -> list[str]:
    return ExtractedInvoice.model_validate(invoice).missing()


def retry(session: Session, engine: Engine, run_id: str, who: Principal) -> WorkflowRun:
    """Put a failed run back in the queue at the step that failed."""
    if not (who.can(SUBMIT) or who.can(APPROVE)):
        raise NotAllowed("Your role cannot retry runs")
    run = session.get(WorkflowRun, run_id, with_for_update=True)
    if run is None or run.status != FAILED:
        raise NotPossible("Only a failed run can be retried")
    audit.record(session, who.username, "run.retried", run.id, error=run.error)
    engine.resume(run)
    return run
