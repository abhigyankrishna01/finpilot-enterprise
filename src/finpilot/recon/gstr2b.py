"""GSTR-2B reconciliation: how much input tax credit do vendors' filings support?"""

from datetime import date
from typing import Any

from finpilot.gst import financial_year, normalise_number

Record = dict[str, Any]
TOLERANCE = 100  # one rupee


def _key(gstin: str, number: str, on: str) -> tuple[str, str, str]:
    return gstin, normalise_number(number), financial_year(date.fromisoformat(on))


def reconcile(bills: list[Record], entries: list[Record], vendors: list[Record]) -> Record:
    by_id = {v["id"]: v for v in vendors}
    names = {v["gstin"]: v["name"] for v in vendors}
    filed = {_key(e["supplier_gstin"], e["number"], e["date"]): e for e in entries}
    rows: list[Record] = []

    for bill in bills:
        vendor = by_id[bill["vendor_id"]]
        entry = filed.pop(_key(vendor["gstin"], bill["number"], bill["date"]), None)
        row = {"vendor": vendor["name"], "number": bill["number"], "book_tax": bill["tax"],
               "filed_tax": entry["tax"] if entry else 0}  # fmt: skip
        if entry is None:
            status, note = "missing_in_2b", "Vendor has not reported it; ask them to file GSTR-1"
        elif abs(entry["tax"] - bill["tax"]) > TOLERANCE:
            status, note = "tax_differs", "Vendor reported a different tax amount"
        else:
            status, note = "matched", ""
        rows.append({**row, "status": status, "note": note})
    for (gstin, _, _), entry in filed.items():
        rows.append({
            "vendor": names.get(gstin, gstin), "number": entry["number"], "book_tax": 0,
            "filed_tax": entry["tax"], "status": "missing_in_books",
            "note": "Vendor reported an invoice we have not booked",
        })  # fmt: skip

    booked = sum(r["book_tax"] for r in rows)
    # Claim the lower of the two figures: credit needs both our invoice and their filing.
    supported = sum(min(r["book_tax"], r["filed_tax"]) for r in rows)
    return {
        "rows": rows,
        "booked_credit": booked,
        "supported_credit": supported,
        "credit_at_risk": booked - supported,
        "unbooked_credit": sum(r["filed_tax"] for r in rows if r["status"] == "missing_in_books"),
    }
