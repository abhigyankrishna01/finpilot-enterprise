"""Bank reconciliation: match statement debits to ERP payments, strongest evidence first."""

import re
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from typing import Any

Record = dict[str, Any]
_CHARGES = re.compile(r"\b(?:bank\s+charges?|chgs?|commission)\b", re.IGNORECASE)
_NOISE = {"PVT", "LTD", "LLP", "PRIVATE", "LIMITED", "INDIA", "THE", "AND"}

DATE_WINDOW_DAYS = 3
MAX_BATCH = 6  # largest group of payments tried against one bank debit


@dataclass
class ReconResult:
    matches: list[Record] = field(default_factory=list)
    exceptions: list[Record] = field(default_factory=list)


def _days(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _names_vendor(narration: str, vendor: str) -> bool:
    words = {w for w in re.findall(r"[A-Z]{4,}", vendor.upper())} - _NOISE
    return bool(words & set(re.findall(r"[A-Z]+", narration.upper())))


def reconcile(transactions: list[Record], payments: list[Record]) -> ReconResult:
    """`review` matches are proposals for a person; the others are applied automatically."""
    result = ReconResult()
    debits = [t for t in transactions if t["amount"] < 0 and not t["reconciled"]]
    open_payments = {p["id"]: p for p in payments if p["status"] == "paid" and not p["reconciled"]}

    def take(txn: Record, group: list[Record], rule: str, review: bool) -> None:
        result.matches.append({
            "transaction_id": txn["id"], "payment_ids": [p["id"] for p in group], "rule": rule,
            "review": review, "amount": -txn["amount"], "narration": txn["narration"],
        })  # fmt: skip
        for p in group:
            del open_payments[p["id"]]
        debits.remove(txn)

    # 1. The bank reference is in the narration and the amount agrees.
    for txn in list(debits):
        for p in list(open_payments.values()):
            if p["utr"] and p["utr"] in txn["narration"] and p["amount"] == -txn["amount"]:
                take(txn, [p], "reference and amount", review=False)
                break

    # 2. Amount, date and vendor name agree, and only one payment fits.
    for txn in list(debits):
        fits = [
            p
            for p in open_payments.values()
            if p["amount"] == -txn["amount"]
            and _days(p["date"], txn["date"]) <= DATE_WINDOW_DAYS
            and _names_vendor(txn["narration"], p["vendor_name"])
        ]
        if len(fits) == 1:
            take(txn, fits, "amount, date and vendor", review=False)

    # 3. One debit pays several bills. Adding up is weaker evidence, so a person confirms.
    for txn in list(debits):
        near = [
            p for p in open_payments.values() if _days(p["date"], txn["date"]) <= DATE_WINDOW_DAYS
        ][:20]
        groups = [
            list(g)
            for size in range(2, MAX_BATCH + 1)
            for g in combinations(near, size)
            if sum(p["amount"] for p in g) == -txn["amount"]
        ]
        if len(groups) == 1:
            take(txn, groups[0], "batch total", review=True)

    matched_txns = {m["transaction_id"] for m in result.matches}
    settled = [t for t in transactions if t["id"] in matched_txns]
    for txn in debits:
        result.exceptions.append(_explain(txn, settled))
    for p in open_payments.values():
        result.exceptions.append({
            "code": "PAYMENT_NOT_IN_BANK", "record": p["id"], "amount": p["amount"],
            "message": f"{p['id']} to {p['vendor_name']} on {p['date']} never reached the bank",
        })  # fmt: skip
    return result


def _explain(txn: Record, settled: list[Record]) -> Record:
    base = {"record": txn["id"], "amount": -txn["amount"]}
    if _CHARGES.search(txn["narration"]):
        return {**base, "code": "BANK_CHARGE",
                "message": f"Bank charge with no journal entry: {txn['narration']}"}  # fmt: skip
    payee = set(re.findall(r"[A-Z]{4,}", txn["narration"].upper())) - {"NEFT", "RTGS", "IMPS"}
    for other in settled:
        same_payee = payee & set(re.findall(r"[A-Z]{4,}", other["narration"].upper()))
        if (
            other["amount"] == txn["amount"]
            and same_payee
            and _days(other["date"], txn["date"]) <= 7
        ):
            return {**base, "code": "POSSIBLE_DOUBLE_PAYMENT",
                    "message": f"Same payee and amount as {other['id']} on {other['date']}, "
                    "and only one payment was authorised"}  # fmt: skip
    return {**base, "code": "UNEXPLAINED_DEBIT",
            "message": f"No payment explains this debit: {txn['narration']}"}  # fmt: skip
