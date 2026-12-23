"""Deterministic policy engine.

This is the only place that decides whether money moves. It reads findings and amounts. It
never reads LLM output, so a wrong or manipulated model answer cannot loosen a control.
"""

from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from finpilot.audit import digest
from finpilot.money import format_inr
from finpilot.schemas import SEVERITY, Disposition, Finding


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MatchingRules(_Strict):
    price_tolerance_pct: Decimal
    price_tolerance_amount: int
    line_match_threshold: float
    rounding_amount: int


class AnomalyRules(_Strict):
    min_history: int
    outlier_score: float
    split_window_days: int
    duplicate_window_days: int
    same_po_window_days: int


class ExtractionRules(_Strict):
    min_confidence: float


class Tier(_Strict):
    up_to: int | None
    role: Literal["approver", "controller"]
    count: int


class ApprovalRules(_Strict):
    auto_post_limit: int
    sla_hours: int
    override_comment_min_chars: int
    tiers: list[Tier]


class Policy(_Strict):
    version: str
    matching: MatchingRules
    anomaly: AnomalyRules
    extraction: ExtractionRules
    approvals: ApprovalRules
    dispositions: dict[str, Disposition]

    @property
    def fingerprint(self) -> str:
        return digest(self.model_dump(mode="json"))[:12]

    def classify(self, findings: list[Finding]) -> list[Finding]:
        """Attach dispositions. A code the policy does not know is held, never ignored."""
        return [
            f.model_copy(update={"disposition": self.dispositions.get(f.code, Disposition.HOLD)})
            for f in findings
        ]


class Decision(BaseModel):
    route: Literal["auto_post", "approve", "override", "fix", "reject"]
    role: str | None = None
    count: int = 0
    reasons: list[str]


def load_policy(path: str = "") -> Policy:
    source = Path(path) if path else files("finpilot.controls") / "policy.yaml"
    return Policy.model_validate(yaml.safe_load(source.read_text(encoding="utf-8")))


def tier_for(policy: Policy, amount_paise: int) -> Tier:
    for tier in policy.approvals.tiers:
        if tier.up_to is None or amount_paise <= tier.up_to * 100:
            return tier
    raise ValueError("the policy needs a final tier with up_to: null")


def decide(policy: Policy, findings: list[Finding], amount_paise: int) -> Decision:
    active = [f for f in findings if f.disposition != Disposition.INFO]
    worst = max((f.disposition for f in active), key=SEVERITY.__getitem__, default=Disposition.INFO)
    reasons = [f"{f.code}: {f.message}" for f in active]
    tier = tier_for(policy, amount_paise)

    if worst == Disposition.REJECT:
        return Decision(route="reject", reasons=reasons)
    if worst == Disposition.FIX:
        return Decision(route="fix", role="approver", count=1, reasons=reasons)
    if worst == Disposition.HOLD:
        return Decision(route="override", role="controller", count=tier.count, reasons=reasons)
    if worst == Disposition.REVIEW:
        return Decision(route="approve", role=tier.role, count=tier.count, reasons=reasons)
    limit = policy.approvals.auto_post_limit * 100
    if amount_paise > limit:
        why = f"{format_inr(amount_paise)} is above the auto-post limit of {format_inr(limit)}"
        return Decision(route="approve", role=tier.role, count=tier.count, reasons=[why])
    return Decision(route="auto_post", reasons=["All checks passed within the auto-post limit"])
