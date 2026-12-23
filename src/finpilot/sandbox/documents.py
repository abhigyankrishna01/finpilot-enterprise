"""Builds invoice documents for the demo, the tests and the evaluation set."""

import hashlib
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from finpilot.gst import is_interstate
from finpilot.money import percent_of, round_paise


@dataclass(frozen=True)
class Line:
    description: str
    hsn: str
    quantity: Decimal
    unit_price: int  # paise
    gst_rate: Decimal
    padding: int = 0  # paise added to the line amount, to seed a line that does not multiply out

    @property
    def taxable(self) -> int:
        return round_paise(self.quantity * self.unit_price) + self.padding


@dataclass(frozen=True)
class InvoiceSpec:
    supplier_name: str
    supplier_gstin: str
    buyer_gstin: str
    number: str
    invoice_date: date
    po_number: str | None
    lines: tuple[Line, ...]
    bank_account: str
    ifsc: str
    place_of_supply: str = "29"
    with_irn: bool = True
    tax_type: str | None = None  # force "intra" or "inter" to seed a wrong tax type
    tax_delta: int = 0  # paise added to the printed tax
    total_delta: int = 0  # paise added to the printed total only
    note: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    def but(self, **changes: object) -> "InvoiceSpec":
        return replace(self, **changes)  # type: ignore[arg-type]

    @property
    def taxable(self) -> int:
        return sum(line.taxable for line in self.lines)

    @property
    def tax(self) -> int:
        return sum(percent_of(line.taxable, line.gst_rate) for line in self.lines) + self.tax_delta

    @property
    def total(self) -> int:
        return self.taxable + self.tax + self.total_delta


def _amount(paise: int) -> str:
    return f"{paise // 100:,}.{paise % 100:02d}"


def taxes(spec: InvoiceSpec) -> list[tuple[str, int]]:
    inter = is_interstate(spec.supplier_gstin, spec.place_of_supply)
    if spec.tax_type:
        inter = spec.tax_type == "inter"
    half = spec.tax // 2
    return [("IGST", spec.tax)] if inter else [("CGST", half), ("SGST", spec.tax - half)]


def irn(spec: InvoiceSpec) -> str:
    return hashlib.sha256(f"{spec.supplier_gstin}{spec.number}".encode()).hexdigest()


def render_text(spec: InvoiceSpec) -> str:
    rows = [
        f"{i} {ln.description} {ln.hsn} {ln.quantity} {_amount(ln.unit_price)} "
        f"{ln.gst_rate}% {_amount(ln.taxable)}"
        for i, ln in enumerate(spec.lines, 1)
    ]
    parts = [
        "TAX INVOICE",
        spec.supplier_name,
        f"Supplier GSTIN: {spec.supplier_gstin}",
        f"Buyer GSTIN: {spec.buyer_gstin}",
        f"Invoice No: {spec.number}",
        f"Invoice Date: {spec.invoice_date:%d-%m-%Y}",
        f"PO Number: {spec.po_number}" if spec.po_number else "",
        f"Place of Supply: {spec.place_of_supply}",
        f"IRN: {irn(spec)}" if spec.with_irn else "",
        "# Description HSN Qty Rate GST Amount",
        *rows,
        f"Taxable Value: {_amount(spec.taxable)}",
        *[f"{name}: {_amount(value)}" for name, value in taxes(spec)],
        f"Total Payable: INR {_amount(spec.total)}",
        f"Bank A/c: {spec.bank_account}",
        f"IFSC: {spec.ifsc}",
        spec.note,
    ]
    return "\n".join(p for p in parts if p) + "\n"
