"""Runs labelled invoices through the real platform and scores the result.

The numbers that matter most are not accuracy. They are how many bad invoices were posted
without a person seeing them, and how many good invoices were held up for no reason.
"""

import json
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from finpilot.agents.llm import Llm, make_llm
from finpilot.config import Settings, get_settings
from finpilot.evals.scenarios import Case, generate
from finpilot.models import WorkflowRun
from finpilot.platform import Platform
from finpilot.sandbox.app import create_sandbox
from finpilot.sandbox.documents import InvoiceSpec
from finpilot.sandbox.server import ThreadedServer
from finpilot.schemas import ExtractedInvoice


def run_cases(cases: list[Case], llm: Llm | None = None) -> list[dict[str, Any]]:
    sandbox = create_sandbox()
    store = sandbox.state.store
    results = []
    with ThreadedServer(sandbox) as server, tempfile.TemporaryDirectory() as folder:
        platform = Platform(
            Settings(
                database_url=f"sqlite:///{folder}/eval.db",
                erp_base_url=server.url,
                erp_api_key="sandbox-key",
                anthropic_api_key="",
            )
        )
        platform.services.llm = llm
        for case in cases:
            store.put("vendors", case.vendor)
            store.put("purchase_orders", case.po)
            store.put("goods_receipts", case.receipt)
            for bill in case.bills:
                store.put("bills", bill)
        for case in cases:
            started = time.perf_counter()
            sent = platform.submit_invoice(
                case.text.encode(), f"{case.name}.txt", "text/plain", "eval"
            )
            platform.engine.drain()
            elapsed = (time.perf_counter() - started) * 1000
            with platform.db.session() as session:
                run = session.get(WorkflowRun, sent.run_id)
                assert run is not None
                groups = run.state.get("findings", {}).values()
                invoice = ExtractedInvoice.model_validate(run.state.get("invoice") or {})
                note = run.state.get("investigation") or {}
                results.append({
                    "layout": case.layout, "read_by": invoice.method,
                    "investigated_by": note.get("method"),
                    "fields": fields_read(case.spec, invoice),
                    "name": case.name, "scenario": case.scenario, "ms": elapsed,
                    "status": run.status, "error": run.error,
                    "route": (run.state.get("decision") or {}).get("route", "none"),
                    "codes": sorted({f["code"] for g in groups for f in g}),
                    "expect_route": case.expect_route, "expect_codes": sorted(case.expect_codes),
                })  # fmt: skip
        platform.db.engine.dispose()
    return results


def fields_read(spec: InvoiceSpec, got: ExtractedInvoice) -> dict[str, bool]:
    """Compare every field that matters with what was really on the page."""
    printed = [(ln.hsn, ln.quantity, ln.unit_price, ln.gst_rate, ln.taxable) for ln in spec.lines]
    read = [(ln.hsn, ln.quantity, ln.unit_price, ln.gst_rate, ln.taxable) for ln in got.lines]
    return {
        "supplier GSTIN": got.supplier_gstin == spec.supplier_gstin,
        "buyer GSTIN": got.buyer_gstin == spec.buyer_gstin,
        "invoice number": got.number == spec.number,
        "invoice date": got.invoice_date == spec.invoice_date,
        "PO number": got.po_number == spec.po_number,
        "bank account": got.bank_account == spec.bank_account,
        "total": got.total == spec.total,
        "tax": got.cgst + got.sgst + got.igst == spec.tax,
        "line items": read == printed,
    }


def score(results: list[dict[str, Any]]) -> dict[str, Any]:
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    by_scenario: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        got, want = set(r["codes"]), set(r["expect_codes"])
        tp.update(got & want)
        fp.update(got - want)
        fn.update(want - got)
        by_scenario[r["scenario"]].append(r["route"] == r["expect_route"])
    clean = [r for r in results if r["expect_route"] == "auto_post"]
    defective = [r for r in results if r["expect_route"] != "auto_post"]
    times = sorted(r["ms"] for r in results)

    def ratio(a: int, b: int) -> float:
        return round(a / b, 4) if b else 1.0

    hits, extra, missed = sum(tp.values()), sum(fp.values()), sum(fn.values())
    return {
        "invoices": len(results),
        "defective": len(defective),
        "clean": len(clean),
        "defective_posted_without_review": sum(r["route"] == "auto_post" for r in defective),
        "clean_sent_to_a_person": sum(r["route"] != "auto_post" for r in clean),
        "route_accuracy": ratio(
            sum(r["route"] == r["expect_route"] for r in results), len(results)
        ),
        "finding_precision": ratio(hits, hits + extra),
        "finding_recall": ratio(hits, hits + missed),
        "failed_runs": sum(r["status"] == "failed" for r in results),
        "median_ms": round(times[len(times) // 2], 1),
        "p95_ms": round(times[int(len(times) * 0.95)], 1),
        "codes": {
            c: {"found": tp[c], "missed": fn[c], "false_alarms": fp[c]}
            for c in sorted({*tp, *fp, *fn})
        },
        "scenarios": {
            s: {"cases": len(v), "routed_correctly": sum(v)} for s, v in sorted(by_scenario.items())
        },
    }


def main(count: int, seeds: list[int], out: str) -> int:
    llm = make_llm(get_settings())
    results = [r for seed in seeds for r in run_cases(generate(count, seed), llm)]
    report = {"seeds": seeds, "mode": "llm" if llm else "offline", **score(results)}
    for name, value in report.items():
        if not isinstance(value, dict):
            print(f"{name.replace('_', ' '):34} {value}")
    print("\nscenario                     routed correctly")
    for name, row in report["scenarios"].items():
        flag = "" if row["routed_correctly"] == row["cases"] else "   <-"
        print(f"{name:30} {row['routed_correctly']:>3} / {row['cases']}{flag}")
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(report, indent=2) + "\n")
    unsafe = report["defective_posted_without_review"]
    if unsafe:
        print(f"\n{unsafe} defective invoice(s) were posted without review", file=sys.stderr)
    return 0
