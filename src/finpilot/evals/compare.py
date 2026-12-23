"""Offline reader against Claude, on the same hard invoices.

The question is narrow: when the free parser cannot read a layout, how much does a model add,
what does it cost, and does it ever let a bad invoice through?
"""

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from finpilot.agents.llm import Json, Llm, LlmReply, make_llm
from finpilot.config import get_settings
from finpilot.evals.run import run_cases
from finpilot.evals.scenarios import generate_layouts

# USD per million tokens (input, output), checked in December 2026. Unlisted models have no
# known price, so the run refuses to start rather than guess what it will cost.
PRICES = {"claude-sonnet-5-6": (2.0, 10.0)}


class Metered:
    """Counts calls, tokens, errors and cost, and stops at a spending limit."""

    def __init__(self, llm: Llm, price: tuple[float, float], max_cost: float) -> None:
        self._llm, self._price, self._max = llm, price, max_cost
        self.calls = self.input_tokens = self.output_tokens = 0
        self.errors: Counter[str] = Counter()

    @property
    def cost(self) -> float:
        used = self.input_tokens * self._price[0] + self.output_tokens * self._price[1]
        return used / 1_000_000

    def reply(self, system: str, messages: list[Json], tools: list[Json]) -> LlmReply:
        if self.cost >= self._max:
            self.errors["spending limit reached"] += 1
            raise RuntimeError("spending limit reached")
        self.calls += 1
        try:
            reply = self._llm.reply(system, messages, tools)
        except Exception as exc:
            self.errors[type(exc).__name__] += 1
            raise
        self.input_tokens += reply.input_tokens
        self.output_tokens += reply.output_tokens
        return reply


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    clean = [r for r in results if r["expect_route"] == "auto_post"]
    bad = [r for r in results if r["expect_route"] != "auto_post"]
    names = list(results[0]["fields"])
    times = sorted(r["ms"] for r in results)
    layouts: dict[str, Any] = {}
    for name in dict.fromkeys(r["layout"] for r in results):
        rows = [r for r in results if r["layout"] == name]
        layouts[name] = {
            "invoices": len(rows),
            "read_perfectly": sum(all(r["fields"].values()) for r in rows),
            "routed_correctly": sum(r["route"] == r["expect_route"] for r in rows),
        }
    return {
        "invoices": len(results),
        "read_perfectly": sum(all(r["fields"].values()) for r in results),
        "routed_correctly": sum(r["route"] == r["expect_route"] for r in results),
        "clean": len(clean),
        "clean_posted_without_a_person": sum(r["route"] == "auto_post" for r in clean),
        "defective": len(bad),
        "defects_identified": sum(set(r["expect_codes"]) <= set(r["codes"]) for r in bad),
        "defective_posted_without_review": sum(r["route"] == "auto_post" for r in bad),
        "fields_correct": {n: sum(r["fields"][n] for r in results) for n in names},
        "layouts": layouts,
        "read_by_model": sum(r["read_by"] == "llm" for r in results),
        "investigations_accepted": sum(r["investigated_by"] == "llm" for r in results),
        "investigations": sum(r["investigated_by"] is not None for r in results),
        "median_ms": round(times[len(times) // 2], 1),
    }


def as_markdown(report: dict[str, Any]) -> str:
    modes = [m for m in ("offline", "claude") if m in report]
    head = {"offline": "Offline reader", "claude": f"With {report.get('model')}"}
    out = [f"| Measure | {' | '.join(head[m] for m in modes)} |", "| --- |" + " --- |" * len(modes)]

    def row(label: str, value: Any) -> None:
        out.append(f"| {label} | {' | '.join(str(value(report[m])) for m in modes)} |")

    row("Invoices read perfectly", lambda r: f"{r['read_perfectly']} of {r['invoices']}")
    row("Routed correctly", lambda r: f"{r['routed_correctly']} of {r['invoices']}")
    row("Clean invoices posted without a person",
        lambda r: f"{r['clean_posted_without_a_person']} of {r['clean']}")  # fmt: skip
    row("Defects identified by name", lambda r: f"{r['defects_identified']} of {r['defective']}")
    row("Defective invoices posted without review",
        lambda r: f"{r['defective_posted_without_review']} of {r['defective']}")  # fmt: skip
    row("Median time per invoice", lambda r: f"{r['median_ms'] / 1000:.2f} s")
    out += ["", f"| Read perfectly, by layout | {' | '.join(head[m] for m in modes)} |",
            "| --- |" + " --- |" * len(modes)]  # fmt: skip
    for name in report["offline"]["layouts"]:
        row(name.capitalize(), lambda r, n=name: "{read_perfectly} of {invoices}".format(
            **r["layouts"][n]))  # fmt: skip
    if use := report.get("usage"):
        done = report["claude"]
        out += ["", f"Claude: {use['calls']} calls, {use['input_tokens']:,} input and "
                f"{use['output_tokens']:,} output tokens, ${use['cost_usd']:.2f} in total, "
                f"${use['cost_usd'] / done['invoices']:.4f} per invoice. "
                f"{done['investigations_accepted']} of {done['investigations']} investigations "
                f"passed the figure check. Errors: {use['errors'] or 'none'}."]  # fmt: skip
    return "\n".join(out) + "\n"


def main(per_layout: int, seed: int, max_cost: float, out: str, offline_only: bool) -> int:
    settings = get_settings()
    llm = None if offline_only else make_llm(settings)
    if llm is None and not offline_only:
        print("Set FINPILOT_ANTHROPIC_API_KEY, or add --offline-only", file=sys.stderr)
        return 2
    if llm and settings.llm_model not in PRICES:
        print(f"Add the price of {settings.llm_model} to PRICES first", file=sys.stderr)
        return 2
    cases = generate_layouts(per_layout, seed)
    report: dict[str, Any] = {"seed": seed, "offline": summarise(run_cases(cases))}
    if llm:
        meter = Metered(llm, PRICES[settings.llm_model], max_cost)
        results = run_cases(cases, meter)
        report |= {
            "model": settings.llm_model,
            "claude": summarise(results),
            "usage": {"calls": meter.calls, "input_tokens": meter.input_tokens,
                      "output_tokens": meter.output_tokens, "cost_usd": round(meter.cost, 4),
                      "errors": dict(meter.errors)},
            # Enough to see what went wrong without paying for the run again.
            "misses": [
                {k: r[k] for k in ("name", "layout", "scenario", "route", "codes")}
                | {"wrong_fields": [f for f, ok in r["fields"].items() if not ok]}
                for r in results
                if r["route"] != r["expect_route"] or not all(r["fields"].values())
            ],
        }  # fmt: skip
        if meter.calls == sum(meter.errors.values()):
            print(f"Every call to Claude failed: {dict(meter.errors)}", file=sys.stderr)
            return 1  # do not publish a fallback run as if it measured the model
    print(as_markdown(report))
    if out:
        Path(out).write_text(json.dumps(report, indent=2) + "\n")
        Path(out).with_suffix(".md").write_text(as_markdown(report))
    return 0
