"""Command line: demo, serve, worker, sandbox, eval, verify-audit, create-user."""

import argparse
import getpass
import os
import sys
import threading
import webbrowser

import uvicorn

from finpilot.config import Settings, get_settings


def _demo(args: argparse.Namespace) -> int:
    """Everything in one process: sandbox ERP, API, worker and sample invoices."""
    from finpilot.api.app import create_app
    from finpilot.platform import Platform
    from finpilot.sandbox.app import create_sandbox
    from finpilot.sandbox.documents import render_text
    from finpilot.sandbox.seed import demo_invoices
    from finpilot.sandbox.server import ThreadedServer

    # A fresh in-memory ERP needs a fresh platform database beside it.
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path := f"var/demo.db{suffix}"):
            os.remove(path)
    with ThreadedServer(create_sandbox()) as sandbox:
        settings = Settings(
            env="demo", database_url="sqlite:///var/demo.db", erp_base_url=sandbox.url,
            erp_api_key="sandbox-key",
        )  # fmt: skip
        platform = Platform(settings)
        app = create_app(settings, platform)
        for name, spec in demo_invoices().items():
            platform.submit_invoice(
                render_text(spec).encode(), f"{name}.txt", "text/plain", "asha", source="demo"
            )
            platform.engine.drain()
        platform.start("bank_reconciliation", "Bank reconciliation, November 2026", {}, "asha")
        platform.start(
            "gstr2b_reconciliation",
            "GSTR-2B reconciliation, 2026-10",
            {"period": "2026-10"},
            "asha",
        )
        platform.engine.drain()
        url = f"http://127.0.0.1:{args.port}"
        print(f"\n  FinPilot is running at {url}\n  Pick a demo user on the sign-in page.\n")
        if args.open:
            threading.Timer(1.0, webbrowser.open, [url]).start()
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def _serve(args: argparse.Namespace) -> int:
    from finpilot.api.app import create_app

    uvicorn.run(create_app(get_settings()), host=args.host, port=args.port, log_level="warning")
    return 0


def _worker(_: argparse.Namespace) -> int:
    from finpilot.platform import Platform
    from finpilot.telemetry import setup_logging

    setup_logging()
    stop = threading.Event()
    try:
        Platform(get_settings()).engine.work_forever(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


def _sandbox(args: argparse.Namespace) -> int:
    from finpilot.sandbox.app import create_sandbox

    app = create_sandbox(args.db, get_settings().erp_api_key)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _eval(args: argparse.Namespace) -> int:
    from finpilot.evals.run import main as run_eval

    return run_eval(args.count, args.seeds, args.out)


def _eval_layouts(args: argparse.Namespace) -> int:
    from finpilot.evals.compare import main as compare

    return compare(args.per_layout, args.seed, args.max_cost, args.out, args.offline_only)


def _verify(_: argparse.Namespace) -> int:
    from finpilot import audit
    from finpilot.db import Database

    with Database(get_settings().database_url).session() as session:
        result = audit.verify(session)
    if result["ok"]:
        print(f"Audit chain intact: {result['events']} events, head {result['head']}")
        return 0
    print(f"Audit chain BROKEN at event {result['broken_at']}", file=sys.stderr)
    return 1


def _create_user(args: argparse.Namespace) -> int:
    from finpilot import audit
    from finpilot.db import Database
    from finpilot.models import User
    from finpilot.security import hash_password

    password = getpass.getpass("Password (12+ characters): ")
    if len(password) < 12:
        print("Too short", file=sys.stderr)
        return 1
    db = Database(get_settings().database_url)
    db.create_all()
    with db.session() as session:
        session.merge(
            User(username=args.username, full_name=args.name, role=args.role, active=True,
                 password_hash=hash_password(password))
        )  # fmt: skip
        audit.record(session, "cli", "user.saved", username=args.username, role=args.role)
    print(f"Saved {args.username} as {args.role}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="finpilot")
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="run everything locally with sample data")
    demo.add_argument("--port", type=int, default=8000)
    demo.add_argument("--open", action="store_true", help="open the browser")
    demo.set_defaults(run=_demo)

    serve = commands.add_parser("serve", help="run the API and console")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(run=_serve)

    commands.add_parser("worker", help="run a standalone workflow worker").set_defaults(run=_worker)

    sandbox = commands.add_parser("sandbox", help="run the sandbox ERP")
    sandbox.add_argument("--host", default="127.0.0.1")
    sandbox.add_argument("--port", type=int, default=8100)
    sandbox.add_argument("--db", default="var/sandbox.db")
    sandbox.set_defaults(run=_sandbox)

    evaluate = commands.add_parser("eval", help="measure accuracy on labelled invoices")
    evaluate.add_argument("--count", type=int, default=400)
    evaluate.add_argument("--seeds", type=int, nargs="+", default=[7])
    evaluate.add_argument("--out", default="")
    evaluate.set_defaults(run=_eval)

    layouts = commands.add_parser(
        "eval-layouts", help="compare the offline reader with Claude on hard layouts"
    )
    layouts.add_argument("--per-layout", type=int, default=12)
    layouts.add_argument("--seed", type=int, default=2031)
    layouts.add_argument("--max-cost", type=float, default=5.0, help="stop calling Claude, in USD")
    layouts.add_argument("--offline-only", action="store_true")
    layouts.add_argument("--out", default="")
    layouts.set_defaults(run=_eval_layouts)

    commands.add_parser("verify-audit", help="check the audit hash chain").set_defaults(run=_verify)

    create = commands.add_parser("create-user", help="add or update a user")
    create.add_argument("username")
    create.add_argument("--name", required=True)
    create.add_argument(
        "--role", required=True, choices=["clerk", "approver", "controller", "auditor"]
    )
    create.set_defaults(run=_create_user)

    args = parser.parse_args()
    sys.exit(args.run(args))
