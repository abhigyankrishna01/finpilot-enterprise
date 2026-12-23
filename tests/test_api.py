"""Who may do what, over HTTP."""

import io
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from finpilot.api.app import create_app
from finpilot.config import Settings
from finpilot.sandbox import seed
from finpilot.sandbox.documents import render_text
from finpilot.security import DEMO_PASSWORD

DEMO = seed.demo_invoices()


class Api:
    def __init__(self, world):
        self.world = world
        settings = world.settings.model_copy(update={"run_worker": False})
        self.client = TestClient(create_app(settings, world.platform))

    def as_(self, username):
        login = {"username": username, "password": DEMO_PASSWORD}
        token = self.client.post("/api/auth/login", json=login).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def upload(self, content, name="invoice.txt", media="text/plain", who="asha"):
        files = {"file": (name, content, media)}
        response = self.client.post("/api/invoices", files=files, headers=self.as_(who))
        self.world.platform.engine.drain()
        return response

    def waiting(self, name):
        run_id = self.upload(render_text(DEMO[name])).json()["runs"][0]["run_id"]
        return run_id, self.world.open_approval(run_id).id

    def decide(self, approval_id, who, decision="approve", comment=""):
        response = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            json={"decision": decision, "comment": comment}, headers=self.as_(who),
        )  # fmt: skip
        self.world.platform.engine.drain()
        return response


@pytest.fixture
def api(world):
    return Api(world)


def as_pdf(text: str) -> bytes:
    buffer = io.BytesIO()
    page = canvas.Canvas(buffer)
    y = 800
    for line in text.splitlines():
        page.setFont("Helvetica", 8)
        page.drawString(40, y, line)
        y -= 14
    page.save()
    return buffer.getvalue()


def test_everything_needs_a_sign_in(api):
    for path in ("/api/me", "/api/runs", "/api/approvals", "/api/audit", "/api/reports/summary"):
        assert api.client.get(path).status_code == 401
    bad = {"Authorization": "Bearer nonsense"}
    assert api.client.get("/api/me", headers=bad).status_code == 401


def test_wrong_password_is_refused(api):
    body = {"username": "asha", "password": "wrong"}
    assert api.client.post("/api/auth/login", json=body).status_code == 401


@pytest.mark.parametrize(
    ("who", "path", "status"),
    [("asha", "/api/audit", 403), ("rohan", "/api/audit", 403), ("nisha", "/api/audit", 200),
     ("nisha", "/api/runs", 200)],
)  # fmt: skip
def test_the_audit_trail_is_for_auditors_and_controllers(api, who, path, status):
    assert api.client.get(path, headers=api.as_(who)).status_code == status


def test_an_auditor_cannot_submit(api):
    assert api.upload(b"x", who="nisha").status_code == 403


def test_pdf_and_email_give_the_same_invoice(api):
    spec = DEMO["01-clean-fasteners"]
    pdf = as_pdf(render_text(spec))
    mail = EmailMessage()
    mail["From"] = "accounts@deccan.example"
    mail.set_content("Please find our invoice attached.")
    mail.add_attachment(pdf, maintype="application", subtype="pdf", filename="inv.pdf")
    sent = api.upload(mail.as_bytes(), "mail.eml", "message/rfc822").json()["runs"]
    run = api.world.run(sent[0]["run_id"])
    assert run.status == "completed"
    assert run.state["invoice"]["number"] == spec.number


def test_unreadable_files_are_refused_at_the_door(api):
    assert api.upload(b"\xff\xfe\x00\x81", "scan.bin", "image/png").status_code == 415
    assert api.upload(b"%PDF-1.4 broken", "x.pdf", "application/pdf").status_code == 415


def test_approval_posts_the_bill(api):
    run_id, approval = api.waiting("02-price-variance-steel")
    assert api.decide(approval, "rohan").json() == {"status": "approved"}
    assert api.world.run(run_id).status == "completed"
    assert api.decide(approval, "kavya").status_code == 409  # already decided


def test_a_clerk_cannot_approve(api):
    _, approval = api.waiting("02-price-variance-steel")
    assert api.decide(approval, "asha").status_code == 403


def test_an_approver_cannot_override_a_hold(api):
    _, approval = api.waiting("06-wrong-tax-type-electricals")
    assert api.decide(approval, "rohan", comment="I am quite sure about it").status_code == 403


def test_an_override_needs_a_written_reason(api):
    run_id, approval = api.waiting("06-wrong-tax-type-electricals")
    assert api.decide(approval, "kavya", comment="ok").status_code == 409
    assert (
        api.decide(approval, "kavya", comment="Vendor will issue a credit note").status_code == 200
    )
    assert api.world.run(run_id).status == "completed"


def test_whoever_corrects_an_invoice_cannot_approve_it(api):
    run_id, _ = api.waiting("02-price-variance-steel")
    body = {"corrections": {"number": "KSW-9018"}}
    url = f"/api/runs/{run_id}/recheck"
    assert api.client.post(url, json=body, headers=api.as_("rohan")).status_code == 200
    api.world.platform.engine.drain()
    fresh = api.world.open_approval(run_id).id
    assert api.decide(fresh, "rohan").status_code == 403
    assert api.decide(fresh, "kavya").status_code == 200


def test_very_large_bills_need_two_different_controllers(api):
    api.world.erp.put(
        "/_sandbox/purchase_orders/PO-4110", json={"status": "open"}
    ).raise_for_status()
    from datetime import date

    spec = seed.clean_invoice("PO-4110", "KSW-9100", date(2026, 11, 20), [200])
    run_id = api.upload(render_text(spec)).json()["runs"][0]["run_id"]
    approval = api.world.open_approval(run_id)
    assert (approval.required_role, approval.required_count) == ("controller", 2)
    assert api.decide(approval.id, "kavya").json() == {"status": "open"}
    assert api.decide(approval.id, "kavya").status_code == 403  # one person, one vote
    assert api.world.bills("KSW-9100") == []
    assert api.decide(approval.id, "dev").json() == {"status": "approved"}
    assert len(api.world.bills("KSW-9100")) == 1


def test_a_broken_invoice_can_be_corrected_but_not_approved(api):
    spec = DEMO["01-clean-fasteners"].but(po_number="PO-9999")
    run_id = api.upload(render_text(spec)).json()["runs"][0]["run_id"]
    approval = api.world.open_approval(run_id).id
    assert api.decide(approval, "kavya", comment="Just post it please, thanks").status_code == 409
    body = {"corrections": {"po_number": "PO-4101"}}
    url = f"/api/runs/{run_id}/recheck"
    assert api.client.post(url, json=body, headers=api.as_("asha")).status_code == 200
    api.world.platform.engine.drain()
    assert api.world.run(run_id).status == "completed"


def test_recheck_after_goods_arrive(api):
    run_id, _ = api.waiting("03-billed-before-receipt-freight")
    receipt = {"id": "GRN-X", "po_number": "PO-4103", "received_on": "2026-11-20",
               "lines": [{"po_line": 1, "accepted_quantity": "3"}]}  # fmt: skip
    api.world.erp.post("/erp/goods-receipts", json=receipt, headers={"Idempotency-Key": "g"})
    api.client.post(f"/api/runs/{run_id}/recheck", json={}, headers=api.as_("asha"))
    api.world.platform.engine.drain()
    assert "QTY_EXCEEDS_RECEIPT" not in api.world.codes(run_id)


def test_bank_accounts_are_masked_in_run_details(api):
    run_id, _ = api.waiting("05-changed-bank-account-chairs")
    detail = api.client.get(f"/api/runs/{run_id}", headers=api.as_("rohan")).json()
    detail["state"].pop("text")  # the source document is shown as received
    assert "110098234471" not in str(detail)
    assert "••••4471" in str(detail)


def test_reports_add_up(api):
    for spec in DEMO.values():
        api.upload(render_text(spec))
    report = api.client.get("/api/reports/summary", headers=api.as_("nisha")).json()
    assert (report["invoices"], report["posted"], report["rejected"], report["waiting"]) == (
        8,
        1,
        1,
        6,
    )
    assert sum(report["payables_ageing"].values()) == report["posted_value"]


def test_production_refuses_demo_secrets_and_users():
    with pytest.raises(RuntimeError):
        Settings(_env_file=None, env="production").check()


def test_operations_endpoints(api):
    assert api.client.get("/healthz").json()["status"] == "ok"
    assert api.client.get("/readyz").status_code == 200
    api.upload(render_text(DEMO["01-clean-fasteners"]))
    assert "finpilot_step_seconds" in api.client.get("/metrics").text
