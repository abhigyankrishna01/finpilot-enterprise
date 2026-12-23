"""Anomaly agent: duplicates, unusual amounts and split invoices."""

from datetime import date
from statistics import median
from typing import Any

from finpilot.controls.policy import AnomalyRules, Policy
from finpilot.gst import financial_year, normalise_number
from finpilot.money import format_inr
from finpilot.schemas import ExtractedInvoice, Finding

NAME = "anomaly"
Record = dict[str, Any]


def _one_typo(a: str, b: str) -> bool:
    """Same length and one adjacent swap, or a look-alike character (O/0, I/1, S/5, B/8)."""
    if len(a) != len(b) or a == b:
        return False
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    if len(diff) == 2 and diff[1] == diff[0] + 1:
        i, j = diff
        return a[i] == b[j] and a[j] == b[i]
    alike = [{"O", "0"}, {"I", "1"}, {"S", "5"}, {"B", "8"}, {"L", "1"}]
    return all({a[i], b[i]} in alike for i in diff)


def find_duplicate(
    invoice: ExtractedInvoice, posted: list[Record], open_runs: list[Record], rules: AnomalyRules
) -> Finding | None:
    assert invoice.number and invoice.invoice_date and invoice.total is not None
    key, on = normalise_number(invoice.number), invoice.invoice_date
    for other, is_posted in [(b, True) for b in posted] + [(r, False) for r in open_runs]:
        other_date = date.fromisoformat(other["date"])
        other_key = normalise_number(other["number"])
        same_year = financial_year(other_date) == financial_year(on)
        apart = abs((on - other_date).days)
        evidence = {"other": other["id"], "number": other["number"], "date": other["date"]}
        if key == other_key and same_year:
            where = "is already posted" if is_posted else "is already being processed"
            return Finding(
                code="DUPLICATE_EXACT" if is_posted else "DUPLICATE_SUSPECTED",
                agent=NAME, impact_paise=invoice.total, evidence=evidence,
                message=f"Invoice {other['number']} from this vendor {where} ({other['id']})",
            )  # fmt: skip
        # Same amount alone is normal for recurring bills, so ask for a second signal. Monthly
        # services repeat the PO and the amount too, which is why that window is short.
        po = invoice.po_number
        same_po = po is not None and other.get("po_number") == po
        resent = same_po and apart <= rules.same_po_window_days
        renumbered = key.startswith(other_key) or other_key.startswith(key)
        similar = renumbered or _one_typo(key, other_key)
        if other["total"] == invoice.total and (
            resent or (similar and apart <= rules.duplicate_window_days)
        ):
            return Finding(
                code="DUPLICATE_SUSPECTED",
                agent=NAME, impact_paise=invoice.total, evidence=evidence,
                message=f"Same amount as {other['number']} ({other['id']}) with a near-identical "
                "number or the same PO",
            )  # fmt: skip
    return None


def check(
    invoice: ExtractedInvoice, posted: list[Record], open_runs: list[Record], policy: Policy
) -> list[Finding]:
    if not invoice.number or not invoice.invoice_date or invoice.total is None:
        return []
    rules, total, on = policy.anomaly, invoice.total, invoice.invoice_date
    findings = []
    if duplicate := find_duplicate(invoice, posted, open_runs, rules):
        findings.append(duplicate)
    # A resent invoice is one purchase seen twice, not one purchase split in two.
    twin = duplicate.evidence["other"] if duplicate else None

    history = [b["total"] for b in posted]
    if len(history) >= rules.min_history:
        middle = median(history)
        spread = median(abs(h - middle) for h in history) or middle * 0.01
        z = 0.6745 * (total - middle) / spread
        if z > rules.outlier_score and total > 1.5 * middle:
            findings.append(
                Finding(
                    code="AMOUNT_OUTLIER", agent=NAME, impact_paise=int(total - middle),
                    message=f"{format_inr(total)} is {total / middle:.1f}x this vendor's usual "
                    f"{format_inr(int(middle))}",
                    evidence={"score": round(z, 1), "bills_compared": len(history)},
                )
            )  # fmt: skip

    limit = policy.approvals.auto_post_limit * 100
    recent = [
        b
        for b in [*posted, *open_runs]
        if b["id"] != twin
        and abs((on - date.fromisoformat(b["date"])).days) <= rules.split_window_days
        and limit // 2 <= b["total"] <= limit
    ]
    combined = total + sum(b["total"] for b in recent)
    if limit // 2 <= total <= limit and recent and combined > limit:
        findings.append(
            Finding(
                code="SPLIT_SUSPECTED", agent=NAME, impact_paise=combined,
                message=f"{len(recent) + 1} invoices in {rules.split_window_days} days stay under "
                f"the auto-post limit but total {format_inr(combined)}",
                evidence={"others": [b["id"] for b in recent]},
            )
        )  # fmt: skip
    return findings
