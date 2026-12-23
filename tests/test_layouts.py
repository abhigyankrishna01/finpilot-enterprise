"""The hard-layout experiment itself has to be right before its numbers mean anything."""

import pytest

from finpilot.agents.intake import state_code
from finpilot.agents.llm import LlmReply, ToolCall
from finpilot.evals.compare import Metered, as_markdown, summarise
from finpilot.evals.layouts import LAYOUTS
from finpilot.evals.run import run_cases
from finpilot.evals.scenarios import generate_layouts
from finpilot.sandbox.documents import irn, taxes


class PerfectReader:
    """Copies each value exactly as the layout printed it, and declines to investigate.

    This shows what the platform does with a flawless reading. It says nothing about how well
    a real model reads.
    """

    def __init__(self, cases):
        self.cases = {c.text: c for c in cases}
        self.layouts = {layout.name: layout for layout in LAYOUTS}

    def reply(self, system, messages, tools):
        text = messages[0]["content"].removeprefix("<document>\n").removesuffix("\n</document>")
        if tools[0]["name"] != "record_invoice":
            return LlmReply(text="no comment", input_tokens=10, output_tokens=5)
        case = self.cases[text]
        s, f = case.spec, self.layouts[case.layout]
        fields = {
            "supplier_name": s.supplier_name, "supplier_gstin": s.supplier_gstin,
            "buyer_gstin": s.buyer_gstin, "number": s.number, "po_number": s.po_number,
            "invoice_date": f.on(s.invoice_date), "place_of_supply": f.state(s.place_of_supply),
            "bank_account": s.bank_account, "ifsc": s.ifsc, "taxable": f.money(s.taxable),
            "total": f.money(s.total), "irn": irn(s) if s.with_irn else "",
            **{name.lower(): f.money(value) for name, value in taxes(s)},
            "lines": [
                {"description": ln.description, "hsn": ln.hsn, "quantity": str(ln.quantity),
                 "unit_price": f.money(ln.unit_price), "gst_rate": str(ln.gst_rate),
                 "taxable": f.money(ln.taxable)}
                for ln in s.lines
            ],
        }  # fmt: skip
        return LlmReply(tool_calls=[ToolCall("1", "record_invoice", fields)],
                        input_tokens=1000, output_tokens=500)  # fmt: skip


def test_a_perfect_reading_routes_every_hard_invoice_correctly():
    cases = generate_layouts(14, 5)
    meter = Metered(PerfectReader(cases), (2.0, 10.0), max_cost=5)
    with_model = summarise(run_cases(cases, meter))
    assert with_model["read_perfectly"] == with_model["invoices"] == 70
    assert with_model["routed_correctly"] == 70
    assert meter.cost > 0 and not meter.errors


def test_without_a_model_hard_layouts_fail_safe():
    offline = summarise(run_cases(generate_layouts(6, 5)))
    assert offline["defective_posted_without_review"] == 0
    assert "Read perfectly" in as_markdown({"offline": offline})


def test_the_spending_limit_stops_calls():
    class Costly:
        def reply(self, *_):
            return LlmReply(input_tokens=0, output_tokens=100_000)  # one dollar

    meter = Metered(Costly(), (2.0, 10.0), max_cost=1.5)
    meter.reply("", [], [])
    meter.reply("", [], [])
    with pytest.raises(RuntimeError):
        meter.reply("", [], [])
    assert meter.calls == 2


@pytest.mark.parametrize("text", ["29", "Karnataka", "Karnataka (29)", "29-Karnataka"])
def test_states_are_understood_however_printed(text):
    assert state_code(text) == "29"
