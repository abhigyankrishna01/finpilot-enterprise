"""Pure functions: money, GST, policy, extraction, matching, reconciliation."""

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finpilot import gst
from finpilot.agents import intake, tax
from finpilot.controls.policy import decide, load_policy
from finpilot.money import format_inr, to_paise
from finpilot.recon import bank, gstr2b
from finpilot.sandbox import seed
from finpilot.sandbox.documents import render_text
from finpilot.schemas import Disposition, Finding

POLICY = load_policy()
BOLTS = seed.clean_invoice("PO-4101", "DF/1", date(2026, 11, 14), [10, 10])


def finding(code: str) -> Finding:
    return POLICY.classify([Finding(code=code, message="m", agent="t")])[0]


# -- money ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "paise"),
    [("₹1,18,000.00", 11800000), ("Rs. 5", 500), ("INR 0.015", 2), ("-3.50", -350)],
)
def test_amounts_parse_exactly(text, paise):
    assert to_paise(text) == paise


@pytest.mark.parametrize("bad", ["", "abc", "1.2.3", "NaN", "Infinity"])
def test_non_amounts_are_refused(bad):
    with pytest.raises(ValueError):
        to_paise(bad)


def test_floats_are_refused():
    with pytest.raises(TypeError):
        to_paise(0.1)  # type: ignore[arg-type]


@given(st.integers(min_value=-(10**14), max_value=10**14))
def test_formatting_an_amount_loses_nothing(paise):
    assert to_paise(format_inr(paise)) == paise


# -- GST --------------------------------------------------------------------------------


def test_gstin_checksum_against_a_published_number():
    assert gst.is_valid_gstin("27AAPFU0939F1ZV")
    assert not gst.is_valid_gstin("27AAPFU0939F1ZW")


@given(st.integers(0, 13), st.sampled_from("0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"))
def test_checksum_catches_every_single_character_error(position, char):
    good = "27AAPFU0939F1ZV"
    if good[position] != char:
        assert gst.gstin_check_digit(good[:position] + char + good[position + 1 : 14]) != "V"


def test_rate_is_the_one_in_force_on_the_invoice_date():
    assert gst.rate_for("252329", date(2025, 9, 21)) == 28
    assert gst.rate_for("252329", date(2025, 9, 22)) == 18
    assert gst.rate_for("0000", date(2026, 1, 1)) is None


def test_document_numbers_compare_across_formats():
    assert gst.normalise_number("inv/0012-A") == gst.normalise_number("INV-12A")
    assert gst.normalise_number("INV-1-12") != gst.normalise_number("INV-11-2")


def test_financial_year_starts_in_april():
    assert gst.financial_year(date(2026, 3, 31)) == "2025-26"
    assert gst.financial_year(date(2026, 4, 1)) == "2026-27"


def test_tax_agent_accepts_a_correct_invoice():
    invoice = intake.parse(render_text(BOLTS))
    assert tax.check(invoice, seed.vendors()[0], seed.BUYER, date(2026, 12, 1)) == []


# -- policy -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rupees", "route", "role", "count"),
    [
        (100_000, "auto_post", None, 0),
        (100_001, "approve", "approver", 1),
        (500_001, "approve", "controller", 1),
        (2_500_001, "approve", "controller", 2),
    ],
)
def test_clean_invoices_are_routed_by_amount(rupees, route, role, count):
    decision = decide(POLICY, [], rupees * 100)
    assert (decision.route, decision.role, decision.count) == (route, role, count)


def test_the_strictest_finding_wins():
    codes = ["PRICE_VARIANCE", "VENDOR_BANK_MISMATCH", "GSTIN_INVALID", "DUPLICATE_EXACT"]
    routes = [decide(POLICY, [finding(c) for c in codes[:n]], 100).route for n in range(1, 5)]
    assert routes == ["approve", "override", "fix", "reject"]


def test_an_unknown_finding_is_held_not_ignored():
    assert finding("SOMETHING_NEW").disposition == Disposition.HOLD


def test_every_finding_an_agent_can_raise_has_a_policy():
    import re
    from pathlib import Path

    folder = Path(intake.__file__).parent
    raised = set()
    for name in ("intake", "vendor", "matching", "tax", "anomaly"):
        source = (folder / f"{name}.py").read_text()
        raised |= set(re.findall(r'"([A-Z][A-Z0-9]*_[A-Z0-9_]+)"', source))
    assert raised == set(POLICY.dispositions)


# -- extraction -------------------------------------------------------------------------


def test_parser_reads_back_what_was_printed():
    invoice = intake.parse(render_text(BOLTS))
    assert invoice.confidence == 1.0
    assert (invoice.number, invoice.total) == (BOLTS.number, BOLTS.total)
    assert [line.quantity for line in invoice.lines] == [Decimal(10), Decimal(10)]


def test_a_missed_line_lowers_confidence():
    text = render_text(BOLTS).replace("\n2 M12 Nyloc", "\nx M12 Nyloc")
    assert intake.parse(text).confidence < POLICY.extraction.min_confidence


@given(st.text(max_size=400))
def test_parser_survives_any_text(text):
    intake.parse(text)


# -- reconciliation ---------------------------------------------------------------------


def test_bank_statement_is_explained():
    result = bank.reconcile(seed.bank_transactions(), seed.payments())
    rules = {m["transaction_id"]: (m["rule"], m["review"]) for m in result.matches}
    assert rules["TXN-1"] == ("reference and amount", False)
    assert rules["TXN-3"] == ("amount, date and vendor", False)
    assert rules["TXN-5"] == ("batch total", True)
    assert {(e["record"], e["code"]) for e in result.exceptions} == {
        ("TXN-7", "POSSIBLE_DOUBLE_PAYMENT"),
        ("TXN-8", "BANK_CHARGE"),
        ("PAY-908", "PAYMENT_NOT_IN_BANK"),
    }


def test_an_ambiguous_batch_is_left_for_a_person():
    def pay(name, amount):
        return {"id": name, "vendor_name": "Zed Ltd", "amount": amount, "date": "2026-11-01",
                "utr": None, "status": "paid", "reconciled": False}  # fmt: skip

    debit = {"id": "T", "date": "2026-11-01", "amount": -300, "narration": "BULK",
             "reconciled": False}  # fmt: skip
    result = bank.reconcile([debit], [pay("A", 100), pay("B", 200), pay("C", 150), pay("D", 150)])
    assert result.matches == []


def test_gstr2b_claims_only_supported_credit():
    bills, statement = seed.register_and_gstr2b()
    result = gstr2b.reconcile(bills, statement["entries"], seed.vendors())
    by_number = {r["number"]: r["status"] for r in result["rows"]}
    assert by_number == {
        "DF/26-27/0311": "matched", "KSW-8842": "matched", "NL/OCT/57": "missing_in_2b",
        "BW-2026-0791": "tax_differs", "CE/1107": "matched", "SOI/449": "missing_in_books",
    }  # fmt: skip
    assert result["credit_at_risk"] == 370000 + 90000
    assert result["supported_credit"] + result["credit_at_risk"] == result["booked_credit"]
