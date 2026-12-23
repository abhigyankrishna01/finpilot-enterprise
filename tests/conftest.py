import os
from collections.abc import Iterator
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from finpilot.config import Settings
from finpilot.models import Approval, WorkflowRun
from finpilot.platform import Platform
from finpilot.sandbox.app import create_sandbox
from finpilot.sandbox.documents import InvoiceSpec, render_text
from finpilot.sandbox.server import ThreadedServer

POSTGRES = os.environ.get("FINPILOT_TEST_DATABASE_URL", "")


class World(SimpleNamespace):
    """A platform wired to a live sandbox ERP over HTTP."""

    platform: Platform
    erp: httpx.Client

    def send(self, spec: InvoiceSpec, who: str = "asha", drain: bool = True) -> str:
        body = render_text(spec).encode()
        run_id = self.platform.submit_invoice(body, "invoice.txt", "text/plain", who).run_id
        if drain:
            self.platform.engine.drain()
        return run_id

    def run(self, run_id: str) -> WorkflowRun:
        with self.platform.db.session() as session:
            run = session.get(WorkflowRun, run_id)
            assert run is not None
            return run

    def codes(self, run_id: str) -> set[str]:
        groups = self.run(run_id).state.get("findings", {}).values()
        return {f["code"] for g in groups for f in g}

    def open_approval(self, run_id: str) -> Approval:
        with self.platform.db.session() as session:
            return session.query(Approval).filter_by(run_id=run_id, status="open").one()

    def fault(self, path: str, **options: object) -> None:
        self.erp.post("/_sandbox/faults", json={"path_prefix": path, **options}).raise_for_status()

    def bills(self, number: str) -> list[dict]:
        return [b for b in self.erp.get("/erp/bills").json() if b["number"] == number]

    def hurry(self) -> None:
        """Skip the back-off delay, then process what is due."""
        with self.platform.db.session() as session:
            session.query(WorkflowRun).update({"next_attempt_at": 0})
        self.platform.engine.drain()


@pytest.fixture
def world(tmp_path) -> Iterator[World]:
    url = POSTGRES or f"sqlite:///{tmp_path}/test.db"
    with ThreadedServer(create_sandbox()) as server:
        settings = Settings(
            _env_file=None, env="test", database_url=url, erp_base_url=server.url,
            erp_api_key="sandbox-key", erp_timeout_seconds=1, anthropic_api_key="", policy_file="",
        )  # fmt: skip
        if POSTGRES:
            from finpilot.db import make_engine

            engine = make_engine(url)
            with engine.begin() as connection:
                connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
            engine.dispose()
        platform = Platform(settings)
        client = httpx.Client(
            base_url=server.url, headers={"X-Api-Key": "sandbox-key"}, trust_env=False
        )
        yield World(platform=platform, erp=client, settings=settings)
        client.close()
        platform.db.engine.dispose()
