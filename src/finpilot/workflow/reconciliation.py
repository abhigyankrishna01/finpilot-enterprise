"""Bank and GSTR-2B reconciliation workflows."""

from finpilot.audit import digest
from finpilot.money import format_inr
from finpilot.recon import bank, gstr2b
from finpilot.workflow.engine import (
    ApprovalRequest,
    Step,
    StepContext,
    StepResult,
    Workflow,
)


def match_statement(ctx: StepContext) -> StepResult:
    erp = ctx.services.erp
    result = bank.reconcile(erp.bank_transactions(), erp.payments())
    review = [m for m in result.matches if m["review"]]
    return StepResult(
        summary=f"{len(result.matches)} matched, {len(review)} of them to confirm; "
        f"{len(result.exceptions)} exception(s)",
        state={"matches": result.matches, "exceptions": result.exceptions},
        amount=sum(m["amount"] for m in result.matches),
        audit=[("bank.matched", {"matches": len(result.matches),
                                 "exceptions": [e["code"] for e in result.exceptions]})],
    )  # fmt: skip


def apply_certain(ctx: StepContext) -> StepResult:
    certain = [m for m in ctx.state["matches"] if not m["review"]]
    if certain:
        ctx.services.erp.apply_reconciliation(certain, ctx.key)
    result = StepResult(
        summary=f"Applied {len(certain)} certain match(es)",
        audit=[("bank.applied", {"transactions": [m["transaction_id"] for m in certain]})],
    )
    if review := [m for m in ctx.state["matches"] if m["review"]]:
        result.amount = sum(m["amount"] for m in review)
        result.wait = ApprovalRequest(
            title=f"Confirm {len(review)} batch match(es) on the bank statement",
            mode="approve",
            role="approver",
            count=1,
            reasons=[
                f"{m['narration']}: {format_inr(m['amount'])} equals {', '.join(m['payment_ids'])}"
                for m in review
            ],
            payload=review,
        )
    return result


def apply_reviewed(ctx: StepContext) -> StepResult:
    review = [m for m in ctx.state["matches"] if m["review"]]
    if not review:
        return StepResult(summary="Nothing needed confirmation")
    approval = ctx.state.get("approval")
    if not approval or approval["digest"] != digest(review):
        raise RuntimeError("these matches were not approved")
    ctx.services.erp.apply_reconciliation(review, ctx.key)
    return StepResult(
        summary=f"Applied {len(review)} confirmed match(es)",
        audit=[("bank.applied", {"transactions": [m["transaction_id"] for m in review]})],
    )


def compare_2b(ctx: StepContext) -> StepResult:
    erp, period = ctx.services.erp, ctx.state["period"]
    entries = erp.gstr2b(period)
    if not entries:
        raise RuntimeError(f"no GSTR-2B statement is available for {period}")
    result = gstr2b.reconcile(erp.bills(period=period), entries, erp.vendors())
    return StepResult(
        summary=f"{format_inr(result['supported_credit'])} of "
        f"{format_inr(result['booked_credit'])} credit is supported; "
        f"{format_inr(result['credit_at_risk'])} is at risk",
        state={"gstr2b": result},
        amount=result["credit_at_risk"],
        audit=[("gstr2b.compared", {"period": period, "at_risk": result["credit_at_risk"]})],
    )


BANK = Workflow(
    "bank_reconciliation",
    (
        Step("match", "reconciliation", match_statement),
        Step("apply", "action", apply_certain),
        Step("confirm", "action", apply_reviewed),
    ),
)
GSTR2B = Workflow("gstr2b_reconciliation", (Step("compare", "tax", compare_2b),))
