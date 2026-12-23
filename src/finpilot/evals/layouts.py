"""Invoice layouts the offline parser was not written for.

They copy ways that real documents and PDF text extraction differ: other labels, values on the
line below their label, items spread over several lines, reordered columns, and plain letters.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from finpilot.gst import STATES
from finpilot.money import format_inr
from finpilot.sandbox.documents import InvoiceSpec, irn, taxes


def _western(paise: int) -> str:
    return f"{paise // 100:,}.{paise % 100:02d}"


def _indian(paise: int) -> str:
    return format_inr(paise).removeprefix("₹")


@dataclass(frozen=True)
class Layout:
    name: str
    body: Callable[[InvoiceSpec, "Layout"], list[str]]
    money: Callable[[int], str]
    date_format: str
    state: Callable[[str], str]

    def on(self, day: date) -> str:
        return f"{day:{self.date_format}}"

    def render(self, spec: InvoiceSpec) -> str:
        return "\n".join([*self.body(spec, self), *([spec.note] if spec.note else [])]) + "\n"


def _abbreviated(s: InvoiceSpec, f: Layout) -> list[str]:
    return [
        s.supplier_name, f"GST Reg. {s.supplier_gstin}", f"Our ref {s.number}",
        f"Dtd. {f.on(s.invoice_date)}", f"Your order {s.po_number}",
        f"Consignee GST Reg. {s.buyer_gstin}", f"Supply to {f.state(s.place_of_supply)}",
        *([f"e-Inv {irn(s)}"] if s.with_irn else []),
        "Sr Particulars HSN Qty Rate Tax Value",
        *[f"{i}. {ln.description} {ln.hsn} {ln.quantity} {f.money(ln.unit_price)} {ln.gst_rate} "
          f"{f.money(ln.taxable)}" for i, ln in enumerate(s.lines, 1)],
        f"Value of goods {f.money(s.taxable)}",
        *[f"Add {name} {f.money(value)}" for name, value in taxes(s)],
        f"Please remit {f.money(s.total)}", f"to {s.bank_account} / {s.ifsc}",
    ]  # fmt: skip


def _stacked(s: InvoiceSpec, f: Layout) -> list[str]:
    """What a two-column PDF often turns into: every value sits under its label."""
    pairs = [
        ("Sold by", s.supplier_name), ("GSTIN / UIN", s.supplier_gstin),
        ("Billed to: GSTIN / UIN", s.buyer_gstin), ("Bill reference", s.number),
        ("Dated", f.on(s.invoice_date)), ("Buyer's order", s.po_number or ""),
        ("Destination state", f.state(s.place_of_supply)),
        *([("Invoice Reference Number", irn(s))] if s.with_irn else []),
    ]  # fmt: skip
    for ln in s.lines:
        pairs += [("Description of goods", ln.description), ("HSN/SAC", ln.hsn),
                  ("Quantity", f"{ln.quantity} NOS"), ("Rate per NOS", f.money(ln.unit_price)),
                  ("Tax rate", f"{ln.gst_rate} %"), ("Amount", f.money(ln.taxable))]  # fmt: skip
    pairs += [("Net value", f.money(s.taxable)), *[(n, f.money(v)) for n, v in taxes(s)],
              ("Amount chargeable", f.money(s.total)), ("Remit to account", s.bank_account),
              ("Branch IFSC", s.ifsc)]  # fmt: skip
    return [text for pair in pairs for text in pair]


def _blocks(s: InvoiceSpec, f: Layout) -> list[str]:
    items = []
    for i, ln in enumerate(s.lines, 1):
        items += [f"Item {i}: {ln.description}",
                  f"   SAC/HSN {ln.hsn} | {ln.quantity} units @ {f.money(ln.unit_price)}",
                  f"   GST @{ln.gst_rate}% | line value {f.money(ln.taxable)}"]  # fmt: skip
    return [
        f"{s.supplier_name} ({s.supplier_gstin})", f"Bill {s.number} of {f.on(s.invoice_date)}",
        f"Customer: {s.buyer_gstin}, {f.state(s.place_of_supply)}", f"Against: {s.po_number}",
        *([f"Registered e-invoice {irn(s)}"] if s.with_irn else []), *items,
        f"Before tax {f.money(s.taxable)}", *[f"{n} {f.money(v)}" for n, v in taxes(s)],
        f"To pay {f.money(s.total)}", f"Bank {s.bank_account} {s.ifsc}",
    ]  # fmt: skip


def _reordered(s: InvoiceSpec, f: Layout) -> list[str]:
    return [
        f"| Seller | {s.supplier_name} | {s.supplier_gstin} |",
        f"| Purchaser | | {s.buyer_gstin} |",
        f"| Doc | {s.number} | {f.on(s.invoice_date)} | {s.po_number} "
        f"| {f.state(s.place_of_supply)} |",
        *([f"| IRN hash | {irn(s)} |"] if s.with_irn else []),
        "| Value | Tax % | Unit rate | Pcs | Code | Goods |",
        *[f"| {f.money(ln.taxable)} | {ln.gst_rate} | {f.money(ln.unit_price)} | {ln.quantity} | "
          f"{ln.hsn} | {ln.description} |" for ln in s.lines],
        f"| {f.money(s.taxable)} | Sum |", *[f"| {f.money(v)} | {n} |" for n, v in taxes(s)],
        f"| {f.money(s.total)} | Net payable |", f"| {s.bank_account} | {s.ifsc} | Beneficiary |",
    ]  # fmt: skip


def _letter(s: InvoiceSpec, f: Layout) -> list[str]:
    goods = "; ".join(
        f"{ln.quantity} nos. of {ln.description} (HSN {ln.hsn}) at Rs {f.money(ln.unit_price)} "
        f"each, Rs {f.money(ln.taxable)} plus GST at {ln.gst_rate}%" for ln in s.lines
    )  # fmt: skip
    tax = " and ".join(f"{n} of Rs {f.money(v)}" for n, v in taxes(s))
    return [
        s.supplier_name, f"Our GST number is {s.supplier_gstin}.", "", "Dear Sir or Madam,",
        f"This is our bill {s.number} dated {f.on(s.invoice_date)} for supplies to your unit in "
        f"{f.state(s.place_of_supply)} (your GST number {s.buyer_gstin}) under {s.po_number}.",
        f"We supplied {goods}.",
        f"The goods come to Rs {f.money(s.taxable)}. With {tax}, kindly pay Rs {f.money(s.total)}.",
        f"Please transfer it to our account {s.bank_account}, IFSC {s.ifsc}.",
        *([f"The e-invoice is registered under IRN {irn(s)}."] if s.with_irn else []),
        "Thanking you,", "Accounts",
    ]  # fmt: skip


LAYOUTS = (
    Layout("abbreviated labels", _abbreviated, _western, "%d-%m-%Y", str),
    Layout("value under label", _stacked, _indian, "%d %b %Y", lambda c: STATES[c]),
    Layout("item blocks", _blocks, _western, "%d/%m/%Y", lambda c: STATES[c]),
    Layout("reordered columns", _reordered, _indian, "%Y-%m-%d", lambda c: f"{c}-{STATES[c]}"),
    Layout("plain letter", _letter, _indian, "%d %B %Y", lambda c: f"{STATES[c]} ({c})"),
)
