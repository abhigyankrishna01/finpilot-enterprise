"""Vendor agent: is this a vendor we know, and is it really them?"""

from typing import Any

from finpilot.audit import mask_account
from finpilot.schemas import ExtractedInvoice, Finding

NAME = "vendor"


def check(invoice: ExtractedInvoice, vendor: dict[str, Any] | None) -> list[Finding]:
    def finding(code: str, message: str, impact: int = 0, **evidence: Any) -> Finding:
        return Finding(
            code=code, agent=NAME, message=message, impact_paise=impact, evidence=evidence
        )

    if vendor is None:
        return [finding("VENDOR_UNKNOWN", f"No vendor has GSTIN {invoice.supplier_gstin}")]
    findings = []
    if vendor["status"] != "active":
        findings.append(finding("VENDOR_BLOCKED", f"{vendor['name']} is {vendor['status']}"))
    if vendor["gstin_status"] != "active":
        findings.append(
            finding("VENDOR_GSTIN_CANCELLED", "Input tax credit is not available on this invoice")
        )
    # Changed bank details are the usual sign of invoice redirection fraud.
    printed, known = invoice.bank_account, vendor["bank_account"]
    if (printed and printed != known) or (invoice.ifsc and invoice.ifsc != vendor["ifsc"]):
        findings.append(
            finding(
                "VENDOR_BANK_MISMATCH",
                "Bank details differ from the vendor master; call the vendor on a known number",
                impact=invoice.total or 0,
                on_invoice=mask_account(printed), on_master=mask_account(known),
            )
        )  # fmt: skip
    return findings
