"""HTTP API and operations console."""

import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from finpilot import __version__, audit, reports
from finpilot.config import Settings
from finpilot.controls import approvals
from finpilot.intake.documents import UnsupportedDocument
from finpilot.models import Approval, ApprovalVote, AuditEvent, StepRun, User, WorkflowRun
from finpilot.platform import Platform
from finpilot.security import (
    AUDIT,
    DEMO_PASSWORD,
    DEMO_USERS,
    RECONCILE,
    ROLES,
    SUBMIT,
    VIEW,
    Principal,
    check_password,
    hash_password,
    issue_token,
    read_token,
)
from finpilot.telemetry import setup_logging

WEB = Path(__file__).parent.parent / "web"
_DUMMY_HASH = hash_password("no such user")


class Login(BaseModel):
    username: str
    password: str


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=2000)


class RecheckIn(BaseModel):
    corrections: dict[str, str] = {}


class PeriodIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


def create_app(settings: Settings, platform: Platform | None = None) -> FastAPI:
    setup_logging()
    core = platform or Platform(settings)
    core.seed_users()
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker = threading.Thread(target=core.engine.work_forever, args=(stop,), daemon=True)
        if settings.run_worker:
            worker.start()
        yield
        stop.set()
        core.engine.wake()
        if settings.run_worker:
            worker.join(timeout=10)

    app = FastAPI(title="FinPilot Enterprise", version=__version__, lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    def db() -> Iterator[Session]:
        with core.db.session() as session:
            yield session

    # scope="function" commits before the response is sent, so a client never sees a success
    # for a change that then fails to commit.
    Db = Depends(db, scope="function")

    def user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
        username = read_token(settings, credentials.credentials) if credentials else None
        # A short transaction of its own: endpoints that start workflows open another one, and
        # holding this one open meanwhile would deadlock on SQLite's single write lock.
        with core.db.session() as session:
            found = session.get(User, username) if username else None
        if found is None or not found.active:
            raise HTTPException(401, "Sign in again")
        return Principal(found.username, found.role)  # role comes from the database, not the token

    def need(permission: str) -> Callable[..., Principal]:
        def check(who: Principal = Depends(user)) -> Principal:
            if not who.can(permission):
                raise HTTPException(403, "Your role does not allow this")
            return who

        return check

    @app.exception_handler(approvals.NotAllowed)
    async def _not_allowed(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 403)

    @app.exception_handler(approvals.NotPossible)
    async def _not_possible(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(UnsupportedDocument)
    async def _unsupported(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": f"File not accepted: {exc}"}, 415)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if not request.url.path.startswith("/docs"):
            response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:"
        return response

    # -- session ----------------------------------------------------------------------

    @app.post("/api/auth/login")
    def login(body: Login, session: Session = Db) -> dict[str, Any]:
        found = session.get(User, body.username)
        # Hash even for unknown users, so timing does not reveal which usernames exist.
        ok = check_password(body.password, found.password_hash if found else _DUMMY_HASH)
        if not (found and found.active and ok):
            raise HTTPException(401, "Wrong username or password")
        return {"token": issue_token(settings, found.username)}

    @app.get("/api/me")
    def me(who: Principal = Depends(user), session: Session = Db) -> dict[str, Any]:
        found = session.get(User, who.username)
        assert found is not None
        return {"username": who.username, "name": found.full_name, "role": who.role,
                "permissions": sorted(ROLES[who.role]), "entity": settings.entity_name,
                "ai": settings.llm_model if core.services.llm else None,
                "assistant_url": settings.assistant_url or None}  # fmt: skip

    @app.get("/api/demo-users")
    def demo_users() -> list[dict[str, str]]:
        if settings.is_production:
            return []
        return [
            {"username": u, "name": n, "role": r, "password": DEMO_PASSWORD}
            for u, n, r in DEMO_USERS
        ]

    # -- work -------------------------------------------------------------------------

    @app.post("/api/invoices", status_code=202)
    def upload(file: UploadFile, who: Principal = Depends(need(SUBMIT))) -> dict[str, Any]:
        content = file.file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "The file is too large")
        name = Path(file.filename or "invoice").name
        if name.lower().endswith(".eml"):
            found = core.submit_email(content, who.username)
            if not found:
                raise HTTPException(422, "The email has no PDF or text attachment")
        else:
            media = file.content_type or "application/octet-stream"
            found = [core.submit_invoice(content, name, media, who.username)]
        return {"runs": [vars(s) for s in found]}

    @app.post("/api/reconciliations/bank", status_code=202)
    def bank(who: Principal = Depends(need(RECONCILE))) -> dict[str, str]:
        title = f"Bank reconciliation, {date.today():%d %b %Y}"
        return {"run_id": core.start("bank_reconciliation", title, {}, who.username)}

    @app.post("/api/reconciliations/gstr2b", status_code=202)
    def gstr2b(body: PeriodIn, who: Principal = Depends(need(RECONCILE))) -> dict[str, str]:
        title = f"GSTR-2B reconciliation, {body.period}"
        state = {"period": body.period}
        return {"run_id": core.start("gstr2b_reconciliation", title, state, who.username)}

    @app.get("/api/runs", dependencies=[Depends(need(VIEW))])
    def runs(
        kind: str = "", status: str = "", limit: int = Query(50, le=200), session: Session = Db
    ) -> list[dict[str, Any]]:
        query = select(WorkflowRun).order_by(WorkflowRun.created_at.desc()).limit(limit)
        if kind:
            query = query.where(WorkflowRun.kind == kind)
        if status:
            query = query.where(WorkflowRun.status == status)
        return [_run_row(core, r) for r in session.scalars(query)]

    @app.get("/api/runs/{run_id}")
    def run_detail(
        run_id: str, who: Principal = Depends(need(VIEW)), session: Session = Db
    ) -> dict[str, Any]:
        run = session.get(WorkflowRun, run_id)
        if run is None:
            raise HTTPException(404, "No such run")
        steps = session.scalars(
            select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.id)
        )
        items = session.scalars(
            select(Approval).where(Approval.run_id == run_id).order_by(Approval.created_at)
        )
        return {
            **_run_row(core, run),
            "state": _safe_state(run.state),
            "steps": [_columns(s) for s in steps],
            "approvals": [_approval(session, a, run, who) for a in items],
        }

    @app.post("/api/runs/{run_id}/recheck")
    def recheck(
        run_id: str, body: RecheckIn, who: Principal = Depends(user), session: Session = Db
    ) -> dict[str, str]:
        run = approvals.recheck(session, core.engine, run_id, who, body.corrections)
        return {"status": run.status}

    @app.post("/api/runs/{run_id}/retry")
    def retry(run_id: str, who: Principal = Depends(user), session: Session = Db) -> dict[str, str]:
        return {"status": approvals.retry(session, core.engine, run_id, who).status}

    @app.get("/api/approvals")
    def inbox(who: Principal = Depends(need(VIEW)), session: Session = Db) -> list[dict[str, Any]]:
        rows = session.execute(
            select(Approval, WorkflowRun)
            .join(WorkflowRun, WorkflowRun.id == Approval.run_id)
            .where(Approval.status == "open")
            .order_by(Approval.due_at)
        ).all()
        return [_approval(session, a, run, who) for a, run in rows]

    @app.post("/api/approvals/{approval_id}/decision")
    def decide(
        approval_id: str, body: DecisionIn, who: Principal = Depends(user), session: Session = Db
    ) -> dict[str, str]:
        done = approvals.decide(
            session,
            core.engine,
            core.services.policy,
            approval_id,
            who,
            body.decision,
            body.comment,
        )
        return {"status": done.status}

    # -- insight ----------------------------------------------------------------------

    @app.get("/api/reports/summary", dependencies=[Depends(need(VIEW))])
    def report(session: Session = Db) -> dict[str, Any]:
        return reports.summary(session, date.today())

    @app.get("/api/reports/vendors", dependencies=[Depends(need(VIEW))])
    def vendors(session: Session = Db) -> list[dict[str, Any]]:
        return reports.vendor_scorecards(session)

    @app.get("/api/audit", dependencies=[Depends(need(AUDIT))])
    def audit_log(
        run_id: str = "", before: int = 0, limit: int = Query(100, le=500), session: Session = Db
    ) -> list[dict[str, Any]]:
        query = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit)
        if run_id:
            query = query.where(AuditEvent.run_id == run_id)
        if before:
            query = query.where(AuditEvent.seq < before)
        return [_columns(e) for e in session.scalars(query)]

    @app.get("/api/audit/verify", dependencies=[Depends(need(AUDIT))])
    def audit_verify(session: Session = Db) -> dict[str, Any]:
        return audit.verify(session)

    # -- operations -------------------------------------------------------------------

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz")
    def readyz(session: Session = Db) -> dict[str, str]:
        session.execute(text("SELECT 1"))
        return {"status": "ready"}

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/", include_in_schema=False)
    def console() -> FileResponse:
        return FileResponse(WEB / "index.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def _columns(row: Any) -> dict[str, Any]:
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


def _run_row(core: Platform, run: WorkflowRun) -> dict[str, Any]:
    hidden = {"state", "lease_token", "lease_until", "step_index"}
    workflow = core.engine.workflows[run.kind]
    invoice = run.state.get("invoice") or {}
    vendor = run.state.get("vendor") or {}
    return {
        **{k: v for k, v in _columns(run).items() if k not in hidden},
        "step": workflow.steps[run.step_index].name,
        "all_steps": [{"name": s.name, "agent": s.agent} for s in workflow.steps],
        "vendor": vendor.get("name") or invoice.get("supplier_name"),
        "number": invoice.get("number"),
        "route": (run.state.get("decision") or {}).get("route"),
        "findings": [f["code"] for group in run.state.get("findings", {}).values() for f in group],
    }


def _safe_state(value: Any) -> Any:
    """Mask bank accounts everywhere except in the source document itself."""
    if isinstance(value, dict):
        return {
            k: audit.mask_account(v) if k in ("bank_account", "account") else _safe_state(v)
            for k, v in value.items()
        }
    return [_safe_state(v) for v in value] if isinstance(value, list) else value


def _approval(
    session: Session, approval: Approval, run: WorkflowRun, who: Principal
) -> dict[str, Any]:
    votes = session.scalars(
        select(ApprovalVote)
        .where(ApprovalVote.approval_id == approval.id)
        .order_by(ApprovalVote.id)
    ).all()
    voted = any(v.username == who.username for v in votes)
    return {
        **_columns(approval),
        "kind": run.kind,
        "votes": [_columns(v) for v in votes],
        "blocked_because": approvals.blockers(approval, run, who, voted),
    }
