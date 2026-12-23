"""Durable workflow engine.

A run is a row. Workers claim it with a time-limited lease, execute one step at a time and
commit the step's result, its trace, its audit events and the new position in a single
transaction. If a process dies, the lease expires and another worker continues from the last
committed step.

A step may therefore run more than once. Steps that write to other systems pass
`ctx.key`, which is the same for every attempt, so the target system can discard repeats.
"""

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from finpilot import audit
from finpilot.connectors.http import TransientError
from finpilot.db import now_ms
from finpilot.models import Approval, StepRun, WorkflowRun
from finpilot.schemas import Finding
from finpilot.services import Services
from finpilot.telemetry import FINDINGS, RUNS, STEP_SECONDS, log

PENDING, RUNNING, WAITING = "pending", "running", "waiting"
COMPLETED, REJECTED, FAILED = "completed", "rejected", "failed"
SYSTEM = "finpilot"


@dataclass(frozen=True)
class ApprovalRequest:
    title: str
    mode: str  # approve | override | fix
    role: str
    count: int
    reasons: list[str]
    payload: Any  # exactly what will be executed; approvers sign its digest


@dataclass
class StepResult:
    summary: str
    state: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] | None = None
    amount: int | None = None
    wait: ApprovalRequest | None = None
    finish: str | None = None  # end the run now with this status
    rewind_to: str | None = None
    audit: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    write: Callable[[Session], None] | None = None  # runs inside the commit transaction


@dataclass(frozen=True)
class StepContext:
    run_id: str
    step: str
    epoch: int
    state: dict[str, Any]
    services: Services
    created_by: str
    created_at: int

    @property
    def key(self) -> str:
        """Idempotency key: stable across attempts, new after a rewind."""
        return f"{self.run_id}:{self.step}:{self.epoch}"

    def findings(self) -> list[Finding]:
        groups = self.state.get("findings", {}).values()
        return [Finding.model_validate(f) for group in groups for f in group]


@dataclass(frozen=True)
class Step:
    name: str
    agent: str
    run: Callable[[StepContext], StepResult]


@dataclass(frozen=True)
class Workflow:
    kind: str
    steps: tuple[Step, ...]

    def index(self, name: str) -> int:
        return next(i for i, step in enumerate(self.steps) if step.name == name)


class LeaseLost(Exception):
    """Another worker owns this run now. Discard our result."""


class Engine:
    def __init__(self, services: Services, workflows: list[Workflow]) -> None:
        self.services = services
        self.db = services.db
        self.workflows = {w.kind: w for w in workflows}
        self._wake = threading.Event()

    # -- starting and steering runs -------------------------------------------------

    def start(
        self, session: Session, kind: str, title: str, state: dict[str, Any], actor: str
    ) -> WorkflowRun:
        run = WorkflowRun(
            id=f"run_{uuid.uuid4().hex[:16]}",
            kind=kind,
            title=title,
            status=PENDING,
            state=state,
            created_by=actor,
        )
        session.add(run)
        session.flush()
        audit.record(session, actor, "run.started", run.id, kind=kind, title=title)
        return run

    def wake(self) -> None:
        self._wake.set()

    def resume(self, run: WorkflowRun, **state: Any) -> None:
        run.state = {**run.state, **state}
        run.status, run.attempts, run.next_attempt_at = PENDING, 0, 0

    def rewind(self, session: Session, run: WorkflowRun, step: str) -> None:
        """Go back to a step: forget later findings and cancel any open approval."""
        workflow = self.workflows[run.kind]
        index = workflow.index(step)
        dropped = {s.name for s in workflow.steps[index:]}
        kept = {k: v for k, v in run.state.get("findings", {}).items() if k not in dropped}
        run.step_index = index
        run.epoch += 1
        run.error = None
        self.resume(run, findings=kept, approval=None)
        session.execute(
            update(Approval)
            .where(Approval.run_id == run.id, Approval.status == "open")
            .values(status="cancelled")
        )

    # -- executing ------------------------------------------------------------------

    def claim(self) -> tuple[str, str] | None:
        """Take a lease on one due run. The conditional UPDATE lets only one worker win."""
        now = now_ms()
        due = (
            WorkflowRun.status.in_([PENDING, RUNNING]),
            WorkflowRun.next_attempt_at <= now,
            or_(WorkflowRun.lease_token.is_(None), WorkflowRun.lease_until < now),
        )
        with self.db.session() as session:
            candidates = session.scalars(
                select(WorkflowRun.id).where(*due).order_by(WorkflowRun.created_at).limit(10)
            ).all()
            for run_id in candidates:
                token = uuid.uuid4().hex
                won = session.execute(
                    update(WorkflowRun)
                    .where(WorkflowRun.id == run_id, *due)
                    .values(status=RUNNING, lease_token=token, lease_until=self._lease_end())
                )
                if won.rowcount == 1:  # type: ignore[attr-defined]
                    return run_id, token
        return None

    def execute(self, run_id: str, token: str) -> None:
        """Run steps until the run waits, ends, needs a retry, or we lose the lease."""
        try:
            while self._execute_step(run_id, token):
                pass
        except LeaseLost:
            log("engine", "lease lost, result discarded", run_id=run_id)

    def _execute_step(self, run_id: str, token: str) -> bool:
        with self.db.session() as session:
            run = self._owned(session, run_id, token)
            run.lease_until = self._lease_end()
            workflow = self.workflows[run.kind]
            step = workflow.steps[run.step_index]
            attempt = run.attempts + 1
            ctx = StepContext(
                run_id,
                step.name,
                run.epoch,
                run.state,
                self.services,
                run.created_by,
                run.created_at,
            )

        # The step runs outside any transaction, so a slow ERP never holds a database lock.
        started = now_ms()
        result: StepResult | None = None
        error: Exception | None = None
        try:
            result = step.run(ctx)
        except Exception as exc:
            error = exc
        duration = now_ms() - started

        with self.db.session() as session:
            run = self._owned(session, run_id, token)
            if result is not None:
                status, more = "ok", self._advance(session, run, workflow, step, result)
            else:
                assert error is not None
                status, more = self._fail(session, run, step, attempt, error), False
            session.add(
                StepRun(
                    run_id=run_id, epoch=ctx.epoch, step=step.name, agent=step.agent,
                    attempt=attempt, status=status, started_at=started, duration_ms=duration,
                    summary=result.summary if result else str(error),
                )
            )  # fmt: skip
            if not more:
                run.lease_token = None
            final_status = run.status
        STEP_SECONDS.labels(workflow.kind, step.name, status).observe(duration / 1000)
        log("engine", "step finished", run_id=run_id, step=step.name, status=status, ms=duration)
        if not more:
            RUNS.labels(workflow.kind, final_status).inc()
        return more

    def _advance(
        self, session: Session, run: WorkflowRun, workflow: Workflow, step: Step, result: StepResult
    ) -> bool:
        state = {**run.state, **result.state}
        if result.findings is not None:
            found = [f.model_dump(mode="json") for f in result.findings]
            state["findings"] = {**state.get("findings", {}), step.name: found}
            for f in result.findings:
                FINDINGS.labels(f.code, f.disposition).inc()
        run.state, run.attempts, run.error = state, 0, None
        if result.amount is not None:
            run.amount = result.amount
        for action, detail in result.audit:
            audit.record(session, SYSTEM, action, run.id, **detail)
        if result.write:
            result.write(session)

        if result.rewind_to:
            self.rewind(session, run, result.rewind_to)
            run.status = RUNNING
            return True
        if result.finish:
            run.status = result.finish
        elif result.wait:
            self._open_approval(session, run, result.wait)
            run.step_index += 1
            run.status = WAITING
        elif run.step_index + 1 == len(workflow.steps):
            run.status = COMPLETED
        else:
            run.step_index += 1
            return True
        audit.record(session, SYSTEM, f"run.{run.status}", run.id, step=step.name)
        return False

    def _fail(
        self, session: Session, run: WorkflowRun, step: Step, attempt: int, error: Exception
    ) -> str:
        run.attempts = attempt
        run.error = f"{step.name}: {error}"
        if isinstance(error, TransientError) and attempt < self.services.settings.max_attempts:
            delay = min(1000 * 2 ** (attempt - 1), 60_000)
            run.status, run.next_attempt_at = PENDING, now_ms() + delay
            return "retry"
        run.status = FAILED
        audit.record(session, SYSTEM, "run.failed", run.id, step=step.name, error=str(error))
        log("engine", "run failed", run_id=run.id, step=step.name, error=repr(error))
        return "failed"

    def _open_approval(self, session: Session, run: WorkflowRun, ask: ApprovalRequest) -> None:
        approval = Approval(
            id=f"apr_{uuid.uuid4().hex[:16]}",
            run_id=run.id,
            title=ask.title,
            mode=ask.mode,
            required_role=ask.role,
            required_count=ask.count,
            amount=run.amount,
            reasons=ask.reasons,
            payload_digest=audit.digest(ask.payload),
            due_at=now_ms() + self.services.policy.approvals.sla_hours * 3_600_000,
        )
        session.add(approval)
        audit.record(
            session, SYSTEM, "approval.requested", run.id, approval=approval.id, mode=ask.mode,
            role=ask.role, count=ask.count, digest=approval.payload_digest,
        )  # fmt: skip

    def _owned(self, session: Session, run_id: str, token: str) -> WorkflowRun:
        run = session.get(WorkflowRun, run_id, with_for_update=True)
        if run is None or run.lease_token != token:
            raise LeaseLost(run_id)
        return run

    def _lease_end(self) -> int:
        return now_ms() + self.services.settings.lease_seconds * 1000

    # -- workers --------------------------------------------------------------------

    def drain(self) -> int:
        """Execute everything that is due now, then return how many runs were touched."""
        count = 0
        while claimed := self.claim():
            self.execute(*claimed)
            count += 1
        return count

    def work_forever(self, stop: threading.Event, idle_seconds: float = 0.5) -> None:
        while not stop.is_set():
            self._wake.clear()
            try:
                worked = self.drain()
            except Exception as exc:  # the database may be briefly away; keep the worker alive
                log("engine", "worker error", error=repr(exc))
                worked = 0
            if not worked:
                self._wake.wait(idle_seconds)
