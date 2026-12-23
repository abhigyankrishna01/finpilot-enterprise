"""What FinPilot needs from an ERP, and the REST implementation of it.

To connect SAP, Oracle or Tally, implement `Erp` with that system's API. Nothing outside
this package knows which ERP is behind it.
"""

from typing import Any, Protocol

from finpilot.connectors.http import HttpSystem

Record = dict[str, Any]


class Erp(Protocol):
    def vendor_by_gstin(self, gstin: str) -> Record | None: ...
    def vendors(self) -> list[Record]: ...
    def purchase_order(self, number: str) -> Record | None: ...
    def goods_receipts(self, po_number: str) -> list[Record]: ...
    def bills(self, vendor_id: str | None = None, period: str | None = None) -> list[Record]: ...
    def post_bill(self, bill: Record, key: str) -> Record: ...
    def payments(self) -> list[Record]: ...
    def schedule_payment(self, payment: Record, key: str) -> Record: ...
    def bank_transactions(self) -> list[Record]: ...
    def apply_reconciliation(self, matches: list[Record], key: str) -> Record: ...
    def gstr2b(self, period: str) -> list[Record]: ...


class RestErp:
    def __init__(self, system: HttpSystem) -> None:
        self._http = system

    def vendor_by_gstin(self, gstin: str) -> Record | None:
        found = self._http.get("/erp/vendors", gstin=gstin)
        return found[0] if found else None

    def vendors(self) -> list[Record]:
        return self._http.get("/erp/vendors")

    def purchase_order(self, number: str) -> Record | None:
        found = self._http.get("/erp/purchase-orders", number=number)
        return found[0] if found else None

    def goods_receipts(self, po_number: str) -> list[Record]:
        return self._http.get("/erp/goods-receipts", po_number=po_number)

    def bills(self, vendor_id: str | None = None, period: str | None = None) -> list[Record]:
        params = {k: v for k, v in {"vendor_id": vendor_id, "period": period}.items() if v}
        return self._http.get("/erp/bills", **params)

    def post_bill(self, bill: Record, key: str) -> Record:
        return self._http.post("/erp/bills", bill, key)

    def payments(self) -> list[Record]:
        return self._http.get("/erp/payments")

    def schedule_payment(self, payment: Record, key: str) -> Record:
        return self._http.post("/erp/payments", payment, key)

    def bank_transactions(self) -> list[Record]:
        return self._http.get("/bank/transactions")

    def apply_reconciliation(self, matches: list[Record], key: str) -> Record:
        return self._http.post("/erp/reconciliations", {"matches": matches}, key)

    def gstr2b(self, period: str) -> list[Record]:
        return self._http.get("/gstn/gstr2b", period=period)
