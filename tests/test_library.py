"""The policy the assistant quotes must be the policy FinPilot enforces."""

import re
from pathlib import Path

from finpilot.controls.policy import load_policy
from finpilot.sandbox import seed
from finpilot.workflow.invoice import MSME_MAX_DAYS

LIBRARY = Path(__file__).parent.parent / "assistant" / "library"


def clause(document: str, number: str) -> str:
    text = (LIBRARY / f"{document}.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(number)} .+\n(.+)$", text, re.MULTILINE)
    assert found, f"{document} has no clause {number}"
    return found.group(1).replace(",", "")


def test_the_written_policy_matches_the_enforced_one():
    policy = load_policy()
    limits = policy.approvals
    matching = policy.matching
    tolerance = clause("accounts-payable-policy", "2.2")
    assert f"{matching.price_tolerance_pct}%" in tolerance
    assert f"₹{matching.price_tolerance_amount}" in tolerance
    assert f"₹{limits.auto_post_limit}" in clause("accounts-payable-policy", "3.1")
    tiers = clause("accounts-payable-policy", "3.2")
    assert all(f"₹{tier.up_to}" in tiers for tier in limits.tiers if tier.up_to)
    assert f"{MSME_MAX_DAYS} days" in clause("accounts-payable-policy", "4.1")
    assert f"{policy.anomaly.split_window_days} days" in clause("procurement-policy", "2.3")


def test_contract_payment_terms_match_the_vendor_master():
    for vendor in seed.vendors():
        [path] = [
            p for p in LIBRARY.glob("*.md") if f"vendor: {vendor['id']}\n" in p.read_text("utf-8")
        ]
        assert f"{vendor['terms_days']} days" in clause(path.stem, "5.1")
