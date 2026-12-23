"""Invoice-to-pay workflow: the supervisor that puts the agents to work in order."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from finpilot.agents import anomaly, intake, investigator, matching, tax, vendor
from finpilot.audit import digest
from finpilot.connectors.http import ConflictError
from finpilot.controls.policy import decide
from finpilot.gst import normalise_number
from finpilot.intake.documents import to_text
from finpilot.models import Document, Invoice, WorkflowRun
from finpilot.money import format_inr
from finpilot.schemas import Disposition, ExtractedInvoice, Finding
from finpilot.telemetry import ROUTES
from finpilot.workflow.engine import (
    COMPLETED,
    REJECTED,
    ApprovalRequest,
    Step,
    StepContext,
    StepResult,
    Workflow,
)

KIND = "invoice"
MSME_MAX_DAYS = 45  # MSMED Act, section 15: the latest agreed due date for a small supplier


def _invoice(ctx: StepContext) -> ExtractedInvoice:
    return ExtractedInvoice.model_validate(ctx.state["invoice"])


def _projection(ctx: StepContext, **values: Any):  # type: ignore[no-untyped-def]
    """Update the searchable invoice row inside the step's commit transaction."""

    def write(session: Session) -> None:
        row = session.get(Invoice, ctx.run_id)
        if row is None:
            row = Invoice(run_id=ctx.run_id)
            session.add(row)
        for name, value in values.items():
            setattr(row, name, value)

    return write


def _describe(findings: list[Finding], clean: str) -> str:
    names = [f.code.replace("_", " ").capitalize() for f in findings]
    return "Found: " + ", ".join(names) if names else clean


def read(ctx: StepContext) -> StepResult:
    policy = ctx.services.policy
    with ctx.services.db.session() as session:
        doc = session.scalars(select(Document).where(Document.run_id == ctx.run_id)).one()
        content, media_type = doc.content, doc.media_type
    text = to_text(content, media_type)
    invoice = intake.read(text, policy.extraction.min_confidence, ctx.services.llm)
    findings = policy.classify(intake.check(invoice, text, policy.extraction.min_confidence))
    return StepResult(
        summary=f"Read by {invoice.method}, confidence {invoice.confidence:.0%}. "
        + _describe(findings, "All required fields found"),
        state={"invoice": invoice.model_dump(mode="json"), "text": text[:20_000]},
        findings=findings,
        amount=invoice.total or 0,
        write=_projection(ctx, **_projected(invoice), vendor_name=invoice.supplier_name),
        audit=[("invoice.read", {"method": invoice.method, "confidence": invoice.confidence})],
    )


def _projected(invoice: ExtractedInvoice) -> dict[str, Any]:
    return {
        "number": invoice.number,
        "number_key": normalise_number(invoice.number) if invoice.number else None,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "po_number": invoice.po_number,
        "total": invoice.total or 0,
        "tax": invoice.cgst + invoice.sgst + invoice.igst,
    }


def check_vendor(ctx: StepContext) -> StepResult:
    invoice = _invoice(ctx)
    gstin = invoice.supplier_gstin
    record = ctx.services.erp.vendor_by_gstin(gstin) if gstin else None
    findings = vendor.check(invoice, record) if gstin else []
    known = {"vendor_id": record["id"], "vendor_name": record["name"]} if record else {}
    return StepResult(
        summary=_describe(findings, f"{record['name'] if record else 'Vendor'} verified"),
        state={"vendor": record},
        findings=ctx.services.policy.classify(findings),
        amount=invoice.total or 0,
        write=_projection(ctx, **_projected(invoice), **known),
    )


def match_order(ctx: StepContext) -> StepResult:
    invoice, record = _invoice(ctx), ctx.state["vendor"]
    erp = ctx.services.erp
    po = erp.purchase_order(invoice.po_number) if invoice.po_number else None
    receipts = erp.goods_receipts(po["number"]) if po else []
    lines, findings = matching.match(
        invoice, record["id"] if record else None, po, receipts, ctx.services.policy.matching
    )
    return StepResult(
        summary=_describe(findings, "Every line agrees with the PO and receipts"),
        state={"bill_lines": lines, "purchase_order": po, "receipts": receipts},
        findings=ctx.services.policy.classify(findings),
    )


def check_tax(ctx: StepContext) -> StepResult:
    findings = tax.check(
        _invoice(ctx), ctx.state["vendor"], ctx.services.settings.entity_gstin, date.today()
    )
    return StepResult(
        summary=_describe(findings, "GST recomputed and agrees"),
        findings=ctx.services.policy.classify(findings),
    )


def check_anomalies(ctx: StepContext) -> StepResult:
    record = ctx.state["vendor"]
    findings: list[Finding] = []
    if record:
        posted = ctx.services.erp.bills(vendor_id=record["id"])
        findings = anomaly.check(
            _invoice(ctx), posted, _earlier_open(ctx, record["id"]), ctx.services.policy
        )
    return StepResult(
        summary=_describe(findings, "No duplicates or unusual amounts"),
        findings=ctx.services.policy.classify(findings),
    )


def _earlier_open(ctx: StepContext, vendor_id: str) -> list[dict[str, Any]]:
    """Invoices from this vendor still in progress and received before this one.

    Only earlier ones, or two copies in flight would each be flagged as the other's duplicate.
    """
    with ctx.services.db.session() as session:
        rows = session.execute(
            select(Invoice, WorkflowRun)
            .join(WorkflowRun, WorkflowRun.id == Invoice.run_id)
            .where(Invoice.vendor_id == vendor_id, Invoice.outcome == "open")
            .where(Invoice.run_id != ctx.run_id, WorkflowRun.created_at <= ctx.created_at)
        ).all()
        return [
            {"id": inv.run_id, "number": inv.number, "date": inv.invoice_date, "total": inv.total,
             "po_number": inv.po_number}
            for inv, run in rows
            if inv.number and inv.invoice_date
            and (run.created_at, run.id) < (ctx.created_at, ctx.run_id)
        ]  # fmt: skip


def investigate(ctx: StepContext) -> StepResult:
    findings = ctx.findings()
    if all(f.disposition == Disposition.INFO for f in findings):
        return StepResult(summary="Nothing to investigate", state={"investigation": None})
    services = ctx.services
    result = investigator.investigate(
        _invoice(ctx), findings, services.erp, services.llm, services.settings.llm_max_turns
    )
    return StepResult(
        summary=f"{result.root_cause}. Recommends: {result.recommended_action.replace('_', ' ')}",
        state={"investigation": result.model_dump(mode="json")},
        audit=[("invoice.investigated", {"method": result.method, "root_cause": result.root_cause,
                                         "recommended": result.recommended_action})],
    )  # fmt: skip


def build_bill(ctx: StepContext) -> dict[str, Any] | None:
    """The exact bill to post. Bank details come from the vendor master, never the invoice."""
    invoice, record = _invoice(ctx), ctx.state["vendor"]
    if record is None or invoice.missing():
        return None
    assert invoice.invoice_date is not None
    days = min(record["terms_days"], MSME_MAX_DAYS) if record["msme"] else record["terms_days"]
    return {
        "vendor_id": record["id"], "number": invoice.number,
        "date": invoice.invoice_date.isoformat(),
        "due_date": (invoice.invoice_date + timedelta(days=days)).isoformat(),
        "po_number": invoice.po_number if ctx.state["purchase_order"] else None,
        "lines": ctx.state["bill_lines"],
        "taxable": sum(line.taxable for line in invoice.lines),
        "tax": invoice.cgst + invoice.sgst + invoice.igst, "total": invoice.total,
        "pay_to": {"account": record["bank_account"], "ifsc": record["ifsc"]},
    }  # fmt: skip


def route(ctx: StepContext) -> StepResult:
    policy, invoice = ctx.services.policy, _invoice(ctx)
    decision = decide(policy, ctx.findings(), invoice.total or 0)
    ROUTES.labels(decision.route).inc()
    why = decision.reasons[0].split(": ", 1)[-1]
    result = StepResult(
        summary=f"Route: {decision.route.replace('_', ' ')}. {why}",
        state={"decision": decision.model_dump(mode="json"), "bill": build_bill(ctx)},
        audit=[("invoice.routed", {**decision.model_dump(mode="json"), "policy": policy.version,
                                   "policy_hash": policy.fingerprint})],
        write=_projection(ctx, route=decision.route),
    )  # fmt: skip
    if decision.route == "reject":
        result.finish = REJECTED
        result.write = _projection(ctx, route=decision.route, outcome="rejected")
    elif decision.route != "auto_post":
        assert decision.role is not None
        name = (ctx.state["vendor"] or {}).get("name") or invoice.supplier_name or "Unknown vendor"
        result.wait = ApprovalRequest(
            title=f"{name}, invoice {invoice.number or 'without a number'}",
            mode=decision.route,
            role=decision.role,
            count=decision.count,
            reasons=decision.reasons,
            payload=result.state["bill"],
        )
    return result


def post_bill(ctx: StepContext) -> StepResult:
    bill = ctx.state["bill"]
    approval = ctx.state.get("approval")
    if approval and approval["digest"] != digest(bill):
        raise RuntimeError("the bill changed after it was approved")
    if ctx.state["decision"]["route"] != "auto_post" and not approval:
        raise RuntimeError("this bill needs an approval and has none")
    try:
        posted = ctx.services.erp.post_bill(bill, ctx.key)
    except ConflictError as exc:
        if exc.code == "stale":
            return StepResult(
                summary=f"{exc}. Checking the invoice again",
                rewind_to="vendor",
                audit=[("invoice.recheck", {"why": str(exc)})],
            )
        return StepResult(
            summary=f"The ERP refused the bill: {exc}",
            finish=REJECTED,
            write=_projection(ctx, outcome="rejected"),
            audit=[("bill.refused", {"why": str(exc)})],
        )
    return StepResult(
        summary=f"Posted {posted['id']} for {format_inr(posted['total'])}",
        state={"bill_id": posted["id"]},
        write=_projection(
            ctx, outcome="posted", bill_id=posted["id"], due_date=bill["due_date"]
        ),
        audit=[("bill.posted", {"bill": posted["id"], "total": posted["total"],
                                "digest": digest(bill)})],
    )  # fmt: skip


def schedule_payment(ctx: StepContext) -> StepResult:
    """Creates a scheduled payment. Releasing funds stays with treasury in the ERP."""
    bill = ctx.state["bill"]
    payment = ctx.services.erp.schedule_payment(
        {"bill_id": ctx.state["bill_id"], "vendor_id": bill["vendor_id"],
         "vendor_name": ctx.state["vendor"]["name"], "amount": bill["total"],
         "date": bill["due_date"], "pay_to": bill["pay_to"]},
        ctx.key,
    )  # fmt: skip
    return StepResult(
        summary=f"Scheduled {payment['id']} for {bill['due_date']}",
        state={"payment_id": payment["id"]},
        finish=COMPLETED,
        audit=[("payment.scheduled", {"payment": payment["id"], "amount": bill["total"],
                                      "on": bill["due_date"]})],
    )  # fmt: skip


WORKFLOW = Workflow(
    KIND,
    (
        Step("read", intake.NAME, read),
        Step("vendor", vendor.NAME, check_vendor),
        Step("match", matching.NAME, match_order),
        Step("tax", tax.NAME, check_tax),
        Step("anomaly", anomaly.NAME, check_anomalies),
        Step("investigate", investigator.NAME, investigate),
        Step("route", "policy", route),
        Step("post", "action", post_bill),
        Step("pay", "action", schedule_payment),
    ),
)
