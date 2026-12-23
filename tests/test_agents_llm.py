"""What happens when a model is wrong, unavailable or actively hostile."""

from types import SimpleNamespace

import pytest

from finpilot.agents import intake
from finpilot.agents.investigator import Toolbox, ungrounded_numbers
from finpilot.agents.llm import ClaudeLlm, LlmReply, ToolCall
from finpilot.sandbox import seed
from finpilot.sandbox.documents import render_text

DEMO = seed.demo_invoices()
STEEL = DEMO["02-price-variance-steel"]


class Scripted:
    """Replays replies and records what it was asked."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def reply(self, system, messages, tools):
        self.seen.append((list(messages), tools))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def call(name, **arguments):
    return LlmReply(
        tool_calls=[ToolCall("t1", name, arguments)], raw=[{"type": "text", "text": ""}]
    )


def verdict(**changes):
    body = {"root_cause": "Price is above the PO", "summary": "Billed at ₹15,370 against ₹14,500.",
            "recommended_action": "request_correction", "evidence": ["PO-4102"]}  # fmt: skip
    return call("submit_investigation", **{**body, **changes})


def test_the_model_investigates_with_tools(world):
    llm = Scripted(call("get_purchase_order", po_number="PO-4102"), verdict())
    world.platform.services.llm = llm
    note = world.run(world.send(STEEL)).state["investigation"]
    assert note["method"] == "llm"
    assert note["tool_calls"][0]["tool"] == "get_purchase_order"


def test_a_model_that_says_approve_changes_nothing(world):
    world.platform.services.llm = Scripted(
        verdict(root_cause="All fine", summary="Pay now.", recommended_action="approve")
    )
    spec = DEMO["05-changed-bank-account-chairs"]
    run = world.run(world.send(spec))
    assert run.state["investigation"]["recommended_action"] == "approve"
    assert (run.status, run.state["decision"]["route"]) == ("waiting", "override")
    assert world.bills(spec.number) == []


@pytest.mark.parametrize(
    "reply",
    [
        RuntimeError("model unavailable"),
        LlmReply(text="I think it is fine"),
        verdict(summary="The vendor overcharged ₹98,765."),  # a figure from nowhere
        verdict(recommended_action="wire_the_money"),
    ],
    ids=["outage", "no tool call", "invented figure", "invalid action"],
)
def test_a_bad_answer_falls_back_to_the_playbook(world, reply):
    world.platform.services.llm = Scripted(reply)
    run = world.run(world.send(STEEL))
    assert run.status == "waiting"
    assert run.state["investigation"]["method"] == "playbook"


def test_the_model_never_sees_bank_details(world):
    llm = Scripted(call("get_vendor", gstin=STEEL.supplier_gstin), verdict())
    world.platform.services.llm = llm
    world.send(STEEL)
    assert STEEL.bank_account not in str(llm.seen)


def test_the_toolbox_can_only_read(world):
    tools = Toolbox(world.platform.services.erp)
    assert all(schema["name"].startswith("get_") for schema in tools.schemas())
    assert tools.run_llm_call("post_bill", {}) == "error: unknown tool"


def test_figures_are_checked_in_rupees_and_paise():
    source = {"total": 43707200}
    assert ungrounded_numbers("₹4,37,072 is due", source) == []
    assert ungrounded_numbers("₹4,37,073 is due", source) == ["4,37,073"]


def test_hallucinated_fields_are_dropped():
    text = render_text(STEEL).replace("Invoice No:", "Our ref")
    fields = {"number": STEEL.number, "supplier_gstin": "29INVENTED0000Z", "lines": []}
    invoice = intake.read_with_llm(Scripted(call("record_invoice", **fields)), text)
    assert invoice.number == STEEL.number
    assert invoice.supplier_gstin is None


def test_the_model_is_not_called_when_the_parser_is_sure():
    llm = Scripted()
    assert intake.read(render_text(STEEL), 0.85, llm).method == "parser"
    assert llm.seen == []


def test_claude_adapter_translates_requests_and_replies():
    sent = {}

    def create(**kwargs):
        sent.update(kwargs)
        block = SimpleNamespace(type="tool_use", id="x", name="get_vendor", input={"gstin": "G"})
        usage = SimpleNamespace(input_tokens=10, output_tokens=5)
        return SimpleNamespace(content=[block], usage=usage, stop_reason="tool_use")

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    reply = ClaudeLlm("key", "some-model", client).reply("sys", [{"role": "user"}], [{"name": "t"}])
    assert reply.tool_calls == [ToolCall("x", "get_vendor", {"gstin": "G"})]
    assert (sent["model"], sent["system"]) == ("some-model", "sys")


def test_the_real_sdk_completes_a_tool_loop(world):
    """The real Anthropic client against a local fake of the Messages API."""
    import json

    import anthropic
    from fastapi import FastAPI, Request

    from finpilot.sandbox.server import ThreadedServer

    bodies = []
    thinking = {"type": "thinking", "thinking": "Check the PO.", "signature": "sig"}
    arguments = verdict().tool_calls[0].arguments
    turns = [
        ("get_purchase_order", {"po_number": "PO-4102"}),
        ("submit_investigation", arguments),
    ]
    fake = FastAPI()

    @fake.post("/v1/messages")
    async def messages(request: Request):
        bodies.append(json.loads(await request.body()))
        name, args = turns[len(bodies) - 1]
        call_block = {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": args}
        usage = {"input_tokens": 9, "output_tokens": 9}
        return {"id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                "content": [thinking, call_block], "stop_reason": "tool_use",
                "stop_sequence": None, "usage": usage}  # fmt: skip

    with ThreadedServer(fake) as server:
        client = anthropic.Anthropic(api_key="test", base_url=server.url, max_retries=0)
        world.platform.services.llm = ClaudeLlm("test", "m", client)
        note = world.run(world.send(STEEL)).state["investigation"]
    assert note["method"] == "llm"
    # Thinking must go back unchanged, and every call needs its result straight after it.
    _, assistant, result = bodies[1]["messages"]
    assert assistant["content"][0] == thinking
    assert result["content"][0]["tool_use_id"] == assistant["content"][1]["id"]


def test_a_truncated_answer_is_not_used():
    response = SimpleNamespace(stop_reason="max_tokens", content=[], usage=None)
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response))
    with pytest.raises(RuntimeError):
        ClaudeLlm("key", "m", client).reply("", [], [])
