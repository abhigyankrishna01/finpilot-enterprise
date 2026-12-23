"""Tax agent: recomputes GST from first principles and compares it with the invoice."""

from datetime import date
from typing import Any

from finpilot import gst
from finpilot.money import format_inr, percent_of, round_paise
from finpilot.schemas import ExtractedInvoice, Finding

NAME = "tax"


def check(
    invoice: ExtractedInvoice, vendor: dict[str, Any] | None, entity_gstin: str, today: date
) -> list[Finding]:
    findings: list[Finding] = []

    def add(code: str, message: str, impact: int = 0, **evidence: Any) -> None:
        findings.append(
            Finding(code=code, agent=NAME, message=message, impact_paise=impact, evidence=evidence)
        )

    supplier, on, total = invoice.supplier_gstin, invoice.invoice_date, invoice.total
    if supplier is None or on is None or total is None:
        return findings  # intake already raised EXTRACTION_INCOMPLETE

    if not gst.is_valid_gstin(supplier):
        add("GSTIN_INVALID", f"Supplier GSTIN {supplier} fails its checksum")
    if invoice.buyer_gstin != entity_gstin:
        add("BUYER_GSTIN_MISMATCH", f"Billed to {invoice.buyer_gstin}, not to {entity_gstin}")
    if on > today:
        add("FUTURE_DATED", f"Invoice date {on.isoformat()} is in the future")

    expected = 0
    for line in invoice.lines:
        worth = round_paise(line.quantity * line.unit_price)
        if abs(worth - line.taxable) > 100:
            add(
                "LINE_ARITHMETIC",
                f"'{line.description}': {line.quantity} at {format_inr(line.unit_price)} is "
                f"{format_inr(worth)}, but {format_inr(line.taxable)} is charged",
                abs(worth - line.taxable),
            )
        rate = gst.rate_for(line.hsn, on)
        if rate is None:
            add("HSN_UNKNOWN", f"No rate on file for HSN {line.hsn}")
            rate = line.gst_rate
        elif rate != line.gst_rate:
            add(
                "TAX_RATE_MISMATCH",
                f"'{line.description}' (HSN {line.hsn}) is charged {line.gst_rate}%; "
                f"the rate on {on.isoformat()} was {rate}%",
                abs(percent_of(line.taxable, line.gst_rate) - percent_of(line.taxable, rate)),
            )
        # Check the arithmetic at the printed rate, so one mistake is reported once.
        expected += percent_of(line.taxable, line.gst_rate)

    charged = invoice.cgst + invoice.sgst + invoice.igst
    tolerance = 100  # one rupee, for round-off
    if abs(charged - expected) > tolerance:
        add(
            "TAX_ARITHMETIC",
            f"Tax is {format_inr(charged)}; the lines add up to {format_inr(expected)}",
            abs(charged - expected),
        )
    interstate = gst.is_interstate(supplier, invoice.place_of_supply or entity_gstin[:2])
    wrong_type = (invoice.cgst + invoice.sgst) if interstate else invoice.igst
    if wrong_type:
        need, got = ("IGST", "CGST+SGST") if interstate else ("CGST+SGST", "IGST")
        add(
            "TAX_TYPE_WRONG",
            f"{got} is charged but this supply needs {need}; the credit would be denied",
            wrong_type,
        )
    lines_total = sum(line.taxable for line in invoice.lines)
    if abs(lines_total + charged - total) > tolerance:
        add(
            "TOTAL_MISMATCH",
            f"Lines plus tax come to {format_inr(lines_total + charged)}; "
            f"the invoice total is {format_inr(total)}",
            abs(lines_total + charged - total),
        )
    if vendor and vendor["einvoice"] and not (invoice.irn and gst.is_valid_irn(invoice.irn)):
        add("IRN_MISSING", "This vendor must issue e-invoices, and there is no valid IRN", charged)
    return findings
