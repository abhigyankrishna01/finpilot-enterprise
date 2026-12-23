"""Optional LLM access.

Agents see one small interface: send messages and tools, get text and tool calls back. The
Claude implementation is the only code that knows about a vendor SDK.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

from finpilot.config import Settings
from finpilot.telemetry import LLM_TOKENS

Json = dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Json


@dataclass
class LlmReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None  # provider content, echoed back on the next turn


class Llm(Protocol):
    def reply(self, system: str, messages: list[Json], tools: list[Json]) -> LlmReply: ...


class ClaudeLlm:
    def __init__(self, api_key: str, model: str, client: Any = None) -> None:
        if client is None:
            import anthropic  # optional dependency: pip install "finpilot-enterprise[llm]"

            client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=2)
        self._client = client
        self._model = model

    def reply(self, system: str, messages: list[Json], tools: list[Json]) -> LlmReply:
        response = self._client.messages.create(
            model=self._model, max_tokens=4096, system=system, messages=messages, tools=tools
        )
        LLM_TOKENS.labels("input").inc(response.usage.input_tokens)
        LLM_TOKENS.labels("output").inc(response.usage.output_tokens)
        return LlmReply(
            text="".join(b.text for b in response.content if b.type == "text"),
            tool_calls=[
                ToolCall(b.id, b.name, dict(b.input))
                for b in response.content
                if b.type == "tool_use"
            ],
            raw=response.content,
        )


def make_llm(settings: Settings) -> Llm | None:
    if not settings.anthropic_api_key:
        return None
    return ClaudeLlm(settings.anthropic_api_key, settings.llm_model)
