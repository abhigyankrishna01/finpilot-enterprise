"""The application core: what the API, the CLI, the tests and the evaluation all drive."""

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from finpilot import audit
from finpilot.config import Settings
from finpilot.intake.documents import attachments, to_text
from finpilot.models import Document, User, WorkflowRun
from finpilot.security import DEMO_PASSWORD, DEMO_USERS, hash_password
from finpilot.services import Services, build_services
from finpilot.workflow import invoice, reconciliation
from finpilot.workflow.engine import Engine


@dataclass
class Submission:
    run_id: str
    filename: str
    duplicate_upload: bool


class Platform:
    def __init__(self, settings: Settings, services: Services | None = None) -> None:
        self.settings = settings
        self.services = services or build_services(settings)
        self.db = self.services.db
        self.engine = Engine(
            self.services, [invoice.WORKFLOW, reconciliation.BANK, reconciliation.GSTR2B]
        )

    def seed_users(self) -> None:
        """Create the demo users. Never runs in production."""
        if self.settings.is_production:
            return
        with self.db.session() as session:
            for username, name, role in DEMO_USERS:
                if session.get(User, username) is None:
                    session.add(
                        User(username=username, full_name=name, role=role,
                             password_hash=hash_password(DEMO_PASSWORD))
                    )  # fmt: skip

    def submit_invoice(
        self, content: bytes, filename: str, media_type: str, actor: str, source: str = "upload"
    ) -> Submission:
        """Start a run for a document. The same bytes sent twice return the first run."""
        to_text(content, media_type)  # refuse unreadable files now, while the sender is here
        sha = hashlib.sha256(content).hexdigest()
        with self.db.session() as session:
            if seen := session.get(Document, sha):
                return Submission(seen.run_id, filename, duplicate_upload=True)
            run = self.engine.start(session, invoice.KIND, filename[:200], {}, actor)
            session.add(
                Document(sha256=sha, run_id=run.id, filename=filename[:255], source=source,
                         media_type=media_type, content=content)
            )  # fmt: skip
            audit.record(session, actor, "document.received", run.id, sha256=sha, source=source)
            run_id = run.id
        self.engine.wake()
        return Submission(run_id, filename, duplicate_upload=False)

    def submit_email(self, raw: bytes, actor: str) -> list[Submission]:
        _, files = attachments(raw)
        return [
            self.submit_invoice(f.content, f.filename, f.media_type, actor, source="email")
            for f in files
        ]

    def start(self, kind: str, title: str, state: dict[str, Any], actor: str) -> str:
        with self.db.session() as session:
            run_id = self.engine.start(session, kind, title, state, actor).id
        self.engine.wake()
        return run_id

    def run(self, session: Session, run_id: str) -> WorkflowRun | None:
        return session.scalar(select(WorkflowRun).where(WorkflowRun.id == run_id))
