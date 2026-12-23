"""Structured logs and Prometheus metrics."""

import json
import logging
import sys

from prometheus_client import Counter, Histogram

STEP_SECONDS = Histogram(
    "finpilot_step_seconds", "Duration of a workflow step", ["workflow", "step", "status"]
)
RUNS = Counter(
    "finpilot_runs_total", "Workflow runs by final or waiting status", ["workflow", "status"]
)
FINDINGS = Counter("finpilot_findings_total", "Findings raised", ["code", "disposition"])
ROUTES = Counter("finpilot_routes_total", "Policy decisions on invoices", ["route"])
CONNECTOR_CALLS = Counter("finpilot_connector_calls_total", "Outbound calls", ["system", "outcome"])
LLM_TOKENS = Counter("finpilot_llm_tokens_total", "LLM tokens used", ["direction"])


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        body = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            body["exc"] = self.formatException(record.exc_info)
        return json.dumps(body, default=str)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("finpilot")
    logger.handlers[:] = [handler]
    logger.setLevel(level)
    logger.propagate = False


def log(name: str, message: str, level: int = logging.INFO, **fields: object) -> None:
    logging.getLogger(f"finpilot.{name}").log(level, message, extra={"fields": fields})
