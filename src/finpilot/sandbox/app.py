"""Sandbox ERP, bank and GST portal.

A separate HTTP service, so the platform is exercised over a real network boundary. It
enforces its own rules (duplicate bills, stale PO quantities), honours idempotency keys, and can be
told to fail so that retries and recovery can be demonstrated.
"""

import json
import sqlite3
import threading
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from finpilot.gst import financial_year, normalise_number
from finpilot.sandbox import seed

Record = dict[str, Any]


class Store:
    """A tiny JSON document store on SQLite, so sandbox state survives a restart."""

    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS docs (n INTEGER PRIMARY KEY, kind TEXT, id TEXT, "
            "body TEXT, UNIQUE(kind, id))"
        )
        if not self.all("vendors"):
            self.reset()

    def reset(self) -> None:
        with self.lock:
            self._db.execute("DELETE FROM docs")
            october, statement = seed.register_and_gstr2b()
            for kind, rows in {
                "vendors": seed.vendors(),
                "purchase_orders": seed.purchase_orders(),
                "goods_receipts": seed.goods_receipts(),
                "bills": [*seed.history(), *october],
                "payments": seed.payments(),
                "bank": seed.bank_transactions(),
                "gstr2b": [statement],
            }.items():
                for row in rows:
                    self.put(kind, row)

    def all(self, kind: str) -> list[Record]:
        with self.lock:
            rows = self._db.execute("SELECT body FROM docs WHERE kind=? ORDER BY n", (kind,))
            return [json.loads(body) for (body,) in rows.fetchall()]

    def where(self, kind: str, **filters: str) -> list[Record]:
        """Rows whose top-level fields equal every non-empty filter."""
        used = {k: v for k, v in filters.items() if v}
        clause = "".join(f" AND json_extract(body, '$.{name}') = ?" for name in used)
        with self.lock:
            rows = self._db.execute(
                f"SELECT body FROM docs WHERE kind=?{clause} ORDER BY n", (kind, *used.values())
            )
            return [json.loads(body) for (body,) in rows.fetchall()]

    def get(self, kind: str, key: str) -> Record | None:
        with self.lock:
            row = self._db.execute(
                "SELECT body FROM docs WHERE kind=? AND id=?", (kind, key)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, kind: str, body: Record) -> None:
        with self.lock:
            self._db.execute(
                "INSERT INTO docs (kind, id, body) VALUES (?,?,?) "
                "ON CONFLICT(kind, id) DO UPDATE SET body=excluded.body",
                (kind, body["id"], json.dumps(body)),
            )


def _bill_key(bill: Record) -> tuple[str, str, str]:
    year = financial_year(date.fromisoformat(bill["date"]))
    return bill["vendor_id"], normalise_number(bill["number"]), year


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(409, {"code": code, "message": message})


class Fault(BaseModel):
    path_prefix: str
    status: int = 503
    count: int = 1
    delay_seconds: float = 0
    after_commit: bool = False  # do the work, then fail: the caller cannot tell it succeeded


def create_sandbox(db_path: str = ":memory:", api_key: str = "sandbox-key") -> FastAPI:
    store = Store(db_path)
    faults: list[Fault] = []

    def check_key(x_api_key: str = Header(default="")) -> None:
        if x_api_key != api_key:
            raise HTTPException(401, "bad api key")

    app = FastAPI(title="FinPilot sandbox ERP", dependencies=[Depends(check_key)])
    app.state.store = store

    @app.middleware("http")
    async def inject_faults(request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        fault = next((f for f in faults if f.count > 0 and path.startswith(f.path_prefix)), None)
        if fault is None or path.startswith("/_sandbox"):
            return await call_next(request)
        fault.count -= 1
        if fault.after_commit:
            await call_next(request)
        if fault.delay_seconds:
            time.sleep(fault.delay_seconds)
        return JSONResponse({"detail": "injected fault"}, status_code=fault.status)

    def once(key: str, work):  # type: ignore[no-untyped-def]
        """Run a write at most once per idempotency key; replay the first result after that."""
        if not key:
            raise HTTPException(400, "Idempotency-Key header is required")
        with store.lock:
            if seen := store.get("idempotency", key):
                return seen["result"]
            result = work()
            store.put("idempotency", {"id": key, "result": result})
            return result

    @app.get("/erp/vendors")
    def vendors(gstin: str = "") -> list[Record]:
        return store.where("vendors", gstin=gstin)

    @app.get("/erp/purchase-orders")
    def purchase_orders(number: str = "") -> list[Record]:
        return store.where("purchase_orders", number=number)

    @app.get("/erp/goods-receipts")
    def goods_receipts(po_number: str = "") -> list[Record]:
        return store.where("goods_receipts", po_number=po_number)

    @app.post("/erp/goods-receipts")
    def add_receipt(body: Record, idempotency_key: str = Header(default="")) -> Record:
        def work() -> Record:
            store.put("goods_receipts", body)
            return body

        return once(idempotency_key, work)

    @app.get("/erp/bills")
    def bills(vendor_id: str = "", period: str = "") -> list[Record]:
        rows = store.where("bills", vendor_id=vendor_id)
        return [b for b in rows if b["date"].startswith(period)]

    @app.post("/erp/bills")
    def post_bill(body: Record, idempotency_key: str = Header(default="")) -> Record:
        def work() -> Record:
            key = _bill_key(body)
            for other in store.where("bills", vendor_id=body["vendor_id"]):
                if _bill_key(other) == key:
                    raise _conflict("duplicate", f"already posted as {other['id']}")
            if body.get("po_number"):
                po = store.get("purchase_orders", body["po_number"])
                if po is None:
                    raise HTTPException(422, "unknown purchase order")
                targets = {p["line"]: p for p in po["lines"]}
                matched = [ln for ln in body["lines"] if ln["po_line"] is not None]
                # Optimistic lock: the caller matched against a billed quantity. If another
                # bill landed since, its receipt check is out of date.
                for line in matched:
                    billed = Decimal(targets[line["po_line"]]["billed_quantity"])
                    if billed != Decimal(line["billed_before"]):
                        raise _conflict("stale", f"PO line {line['po_line']} was billed meanwhile")
                for line in matched:
                    target = targets[line["po_line"]]
                    total = Decimal(target["billed_quantity"]) + Decimal(line["quantity"])
                    target["billed_quantity"] = str(total)
                store.put("purchase_orders", po)
            bill = {
                **body,
                "id": f"BILL-{5001 + len(store.all('idempotency'))}",
                "status": "posted",
            }
            store.put("bills", bill)
            return bill

        return once(idempotency_key, work)

    @app.get("/erp/payments")
    def payments() -> list[Record]:
        return store.all("payments")

    @app.post("/erp/payments")
    def schedule_payment(body: Record, idempotency_key: str = Header(default="")) -> Record:
        def work() -> Record:
            payment = {
                **body,
                "id": f"PAY-{1001 + len(store.all('idempotency'))}",
                "utr": None,
                "status": "scheduled",
                "reconciled": False,
            }
            store.put("payments", payment)
            return payment

        return once(idempotency_key, work)

    @app.get("/bank/transactions")
    def bank() -> list[Record]:
        return store.all("bank")

    @app.post("/erp/reconciliations")
    def reconcile(body: Record, idempotency_key: str = Header(default="")) -> Record:
        def work() -> Record:
            for match in body["matches"]:
                for kind, key in [("bank", match["transaction_id"])] + [
                    ("payments", p) for p in match["payment_ids"]
                ]:
                    row = store.get(kind, key)
                    if row is None:
                        raise HTTPException(422, f"unknown record {key}")
                    store.put(kind, {**row, "reconciled": True})
            return {"applied": len(body["matches"])}

        return once(idempotency_key, work)

    @app.get("/gstn/gstr2b")
    def gstr2b(period: str) -> list[Record]:
        statement = store.get("gstr2b", period)
        return statement["entries"] if statement else []

    @app.post("/_sandbox/faults")
    def add_fault(fault: Fault) -> dict[str, int]:
        faults.append(fault)
        return {"active": sum(f.count > 0 for f in faults)}

    @app.post("/_sandbox/reset")
    def reset() -> dict[str, bool]:
        faults.clear()
        store.reset()
        return {"ok": True}

    @app.put("/_sandbox/{kind}/{key}")
    def overwrite(kind: str, key: str, body: Record) -> Record:
        """Edit master data, for example to cancel a vendor's GSTIN."""
        row = {**(store.get(kind, key) or {}), **body, "id": key}
        store.put(kind, row)
        return row

    return app
