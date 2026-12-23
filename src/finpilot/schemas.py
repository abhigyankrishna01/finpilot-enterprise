"""Shapes that move between agents. Agents exchange findings and data, never decisions."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Disposition(StrEnum):
    """What a finding forces, from mildest to strictest. The order matters: max() wins."""

    INFO = "info"  # recorded only
    REVIEW = "review"  # an approver must look
    HOLD = "hold"  # only a controller may override, with a written reason
    FIX = "fix"  # nobody can override; correct the data and recheck, or reject
    REJECT = "reject"  # closed automatically


SEVERITY = {d: i for i, d in enumerate(Disposition)}


class Finding(BaseModel):
    code: str
    message: str
    agent: str
    disposition: Disposition = Disposition.INFO  # set by policy, not by the agent
    impact_paise: int = 0
    evidence: dict[str, Any] = Field(default_factory=dict)


class InvoiceLine(BaseModel):
    description: str
    hsn: str
    quantity: Decimal
    unit_price: int
    gst_rate: Decimal
    taxable: int


class ExtractedInvoice(BaseModel):
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    buyer_gstin: str | None = None
    place_of_supply: str | None = None
    number: str | None = None
    invoice_date: date | None = None
    po_number: str | None = None
    irn: str | None = None
    bank_account: str | None = None
    ifsc: str | None = None
    lines: list[InvoiceLine] = Field(default_factory=list)
    taxable: int | None = None
    cgst: int = 0
    sgst: int = 0
    igst: int = 0
    total: int | None = None
    confidence: float = 0.0
    method: str = "parser"

    REQUIRED: tuple[str, ...] = Field(
        default=("supplier_gstin", "buyer_gstin", "number", "invoice_date", "total"), exclude=True
    )

    def missing(self) -> list[str]:
        gaps = [name for name in self.REQUIRED if getattr(self, name) in (None, "")]
        return gaps if self.lines else [*gaps, "lines"]


Action = Literal[
    "approve", "reject", "request_correction", "wait_for_receipt", "verify_with_vendor"
]


class Investigation(BaseModel):
    """Advisory output of the investigator. The policy engine does not read it."""

    root_cause: str
    summary: str
    recommended_action: Action
    evidence: list[str] = Field(default_factory=list)
    vendor_message: str | None = None
    method: str = "playbook"
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
