"""Matching agent: three-way match of invoice, purchase order and goods receipts."""

from collections import defaultdict
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from finpilot.controls.policy import MatchingRules
from finpilot.money import format_inr, round_paise
from finpilot.schemas import ExtractedInvoice, Finding, InvoiceLine

NAME = "matching"
Record = dict[str, Any]


def similarity(line: InvoiceLine, po_line: Record) -> float:
    a, b = line.description.lower().split(), po_line["description"].lower().split()
    text = SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    return 0.75 * text + (0.25 if line.hsn[:4] == po_line["hsn"][:4] else 0)


def pair_lines(
    lines: list[InvoiceLine], po_lines: list[Record], threshold: float
) -> dict[int, Record]:
    """Best pairs first. Two invoice lines may share a PO line (split deliveries)."""
    scored = sorted(
        ((similarity(ln, p), i, p) for i, ln in enumerate(lines) for p in po_lines),
        key=lambda s: (-s[0], s[1], s[2]["line"]),
    )
    pairs: dict[int, Record] = {}
    for value, i, po_line in scored:
        if value >= threshold and i not in pairs:
            pairs[i] = po_line
    return pairs


def match(
    invoice: ExtractedInvoice,
    vendor_id: str | None,
    po: Record | None,
    receipts: list[Record],
    rules: MatchingRules,
) -> tuple[list[Record], list[Finding]]:
    """Return the bill lines to post and anything that does not agree."""
    findings: list[Finding] = []

    def add(code: str, message: str, impact: int = 0, **evidence: Any) -> None:
        findings.append(
            Finding(code=code, agent=NAME, message=message, impact_paise=impact, evidence=evidence)
        )

    pairs: dict[int, Record] = {}
    if not invoice.po_number:
        add("PO_MISSING", "The invoice does not quote a purchase order")
    elif po is None:
        add("PO_NOT_FOUND", f"{invoice.po_number} does not exist in the ERP")
    elif vendor_id is None:
        pass  # the vendor agent has already stopped this invoice
    elif po["vendor_id"] != vendor_id:
        add("PO_VENDOR_MISMATCH", f"{po['number']} was issued to a different vendor")
    else:
        if po["status"] != "open":
            add("PO_CLOSED", f"{po['number']} is {po['status']}")
        pairs = pair_lines(invoice.lines, po["lines"], rules.line_match_threshold)

    bill_lines = []
    claimed: dict[int, Decimal] = defaultdict(Decimal)
    for i, line in enumerate(invoice.lines):
        target = pairs.get(i)
        bill_lines.append({
            "po_line": target["line"] if target else None,
            "billed_before": target["billed_quantity"] if target else "0",
            "description": line.description, "hsn": line.hsn, "quantity": str(line.quantity),
            "unit_price": line.unit_price, "taxable": line.taxable,
        })  # fmt: skip
        if target:
            claimed[target["line"]] += line.quantity
            _check_price(line, target, rules, add)
        elif pairs or (po and po["vendor_id"] == vendor_id):
            add(
                "LINE_NOT_ON_PO", f"'{line.description}' is not on the purchase order", line.taxable
            )

    if po and pairs:
        _check_quantities(po, receipts, claimed, add)
    # The ERP tracks a running billed quantity, so merge lines that share a PO line.
    return _merge(bill_lines), findings


def _check_price(line: InvoiceLine, target: Record, rules: MatchingRules, add: Any) -> None:
    ordered = target["unit_price"]
    over = line.unit_price - ordered
    impact = round_paise(over * line.quantity)
    pct = Decimal(over) * 100 / ordered
    if over > 0 and (
        pct > rules.price_tolerance_pct or impact > rules.price_tolerance_amount * 100
    ):
        add(
            "PRICE_VARIANCE",
            f"'{line.description}' is billed at {format_inr(line.unit_price)} against "
            f"{format_inr(ordered)} on the PO (+{pct:.1f}%)",
            impact, po_line=target["line"], ordered=ordered, billed=line.unit_price,
        )  # fmt: skip


def _check_quantities(
    po: Record, receipts: list[Record], claimed: dict[int, Decimal], add: Any
) -> None:
    received: dict[int, Decimal] = defaultdict(Decimal)
    for receipt in receipts:
        for row in receipt["lines"]:
            received[row["po_line"]] += Decimal(row["accepted_quantity"])
    for po_line in po["lines"]:
        number = po_line["line"]
        if not claimed[number]:
            continue
        cumulative = Decimal(po_line["billed_quantity"]) + claimed[number]
        ordered, accepted = Decimal(po_line["quantity"]), received[number]
        facts = {
            "po_line": number, "ordered": str(ordered), "received": str(accepted),
            "billed_before": po_line["billed_quantity"], "this_invoice": str(claimed[number]),
        }  # fmt: skip
        name = po_line["description"]
        price = po_line["unit_price"]
        if cumulative > ordered:
            over = cumulative - ordered
            add("QTY_EXCEEDS_ORDER", f"'{name}': {cumulative} billed in total, {ordered} ordered",
                round_paise(over * price), **facts)  # fmt: skip
        elif cumulative > accepted:
            over = cumulative - accepted
            add("QTY_EXCEEDS_RECEIPT",
                f"'{name}': {cumulative} billed in total, {accepted} received",
                round_paise(over * price), **facts)  # fmt: skip


def _merge(lines: list[Record]) -> list[Record]:
    merged: list[Record] = []
    seen: dict[tuple[int, int], Record] = {}
    for line in lines:
        key = (line["po_line"], line["unit_price"])
        if line["po_line"] is not None and key in seen:
            first = seen[key]
            first["quantity"] = str(Decimal(first["quantity"]) + Decimal(line["quantity"]))
            first["taxable"] += line["taxable"]
        else:
            seen[key] = line
            merged.append(line)
    return merged
