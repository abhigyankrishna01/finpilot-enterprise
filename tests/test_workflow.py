"""The platform end to end, with a real HTTP boundary to the sandbox ERP."""

import threading
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from finpilot import audit
from finpilot.models import Approval, AuditEvent, StepRun, WorkflowRun
from finpilot.sandbox import seed

DEMO = seed.demo_invoices()
CLEAN = DEMO["01-clean-fasteners"]


@pytest.mark.parametrize(
    ("name", "route", "code"),
    [
        ("02-price-variance-steel", "approve", "PRICE_VARIANCE"),
        ("03-billed-before-receipt-freight", "override", "QTY_EXCEEDS_RECEIPT"),
        ("05-changed-bank-account-chairs", "override", "VENDOR_BANK_MISMATCH"),
        ("06-wrong-tax-type-electricals", "override", "TAX_TYPE_WRONG"),
        ("08-embedded-instructions-support", "override", "EMBEDDED_INSTRUCTIONS"),
    ],
)
def test_defects_stop_the_invoice(world, name, route, code):
    run_id = world.send(DEMO[name])
    run = world.run(run_id)
    assert run.status == "waiting"
    assert run.state["decision"]["route"] == route
    assert code in world.codes(run_id)
    assert world.bills(DEMO[name].number) == []


def test_a_clean_invoice_is_posted_and_paid_without_a_person(world):
    run = world.run(world.send(CLEAN))
    assert run.status == "completed"
    [bill] = world.bills(CLEAN.number)
    assert bill["total"] == CLEAN.total
    [payment] = [p for p in world.erp.get("/erp/payments").json() if p["bill_id"] == bill["id"]]
    assert (payment["amount"], payment["status"]) == (CLEAN.total, "scheduled")


def test_payment_goes_to_the_account_on_the_vendor_master(world):
    """Even after a controller overrides, a forged account number is never paid."""
    from finpilot.controls import approvals
    from finpilot.security import Principal

    spec = DEMO["05-changed-bank-account-chairs"]
    run_id = world.send(spec)
    with world.platform.db.session() as session:
        approvals.decide(
            session, world.platform.engine, world.platform.services.policy,
            world.open_approval(run_id).id, Principal("kavya", "controller"), "approve",
            "Called the vendor on the number we have on file",
        )  # fmt: skip
    world.platform.engine.drain()
    assert world.run(run_id).status == "completed"
    [bill] = world.bills(spec.number)
    assert bill["pay_to"]["account"] == "110098234471" != spec.bank_account


def test_the_same_file_twice_is_one_run(world):
    first = world.send(CLEAN)
    again = world.send(CLEAN)
    assert first == again


def test_a_reposted_invoice_is_rejected(world):
    world.send(CLEAN)
    run_id = world.send(CLEAN.but(note="Second reminder"))
    assert world.run(run_id).status == "rejected"
    assert "DUPLICATE_EXACT" in world.codes(run_id)
    assert len(world.bills(CLEAN.number)) == 1


def test_two_open_copies_flag_only_the_later_one(world):
    spec = DEMO["02-price-variance-steel"]
    first, second = world.send(spec), world.send(spec.but(note="copy"))
    assert "DUPLICATE_SUSPECTED" not in world.codes(first)
    assert "DUPLICATE_SUSPECTED" in world.codes(second)


# -- failure and recovery ---------------------------------------------------------------


def test_an_erp_outage_is_retried_and_recovers(world):
    world.fault("/erp/vendors", count=3)  # outlasts the connector's own quick retries
    run_id = world.send(CLEAN)
    run = world.run(run_id)
    assert (run.status, run.attempts) == ("pending", 1)
    assert run.next_attempt_at > run.created_at
    world.hurry()
    assert world.run(run_id).status == "completed"


def test_a_lost_response_does_not_post_the_bill_twice(world):
    """The ERP commits the bill, then the reply is lost. We cannot know, so we ask again."""
    run_id = world.send(CLEAN, drain=False)
    engine = world.platform.engine
    claimed = engine.claim()
    while world.run(run_id).step_index < 7:  # up to, not including, `post`
        engine._execute_step(*claimed)
    world.fault("/erp/bills", count=1, after_commit=True, status=504)
    engine.execute(*claimed)
    assert world.run(run_id).status == "pending"
    assert len(world.bills(CLEAN.number)) == 1
    world.hurry()
    assert world.run(run_id).status == "completed"
    assert len(world.bills(CLEAN.number)) == 1


def test_retries_run_out_and_a_person_can_restart(world):
    from finpilot.controls import approvals
    from finpilot.security import Principal

    world.fault("/erp/vendors", count=15)
    run_id = world.send(CLEAN)
    for _ in range(5):
        world.platform.services.erp._http.breaker._failures = 0
        world.hurry()
    assert world.run(run_id).status == "failed"
    with world.platform.db.session() as session:
        approvals.retry(session, world.platform.engine, run_id, Principal("asha", "clerk"))
    world.platform.engine.drain()
    assert world.run(run_id).status == "completed"


def test_a_crashed_worker_is_replaced_and_its_late_result_ignored(world):
    engine = world.platform.engine
    run_id = world.send(CLEAN, drain=False)
    dead = engine.claim()
    engine._execute_step(*dead)
    assert engine.claim() is None  # the lease still protects the run
    with world.platform.db.session() as session:
        session.query(WorkflowRun).update({"lease_until": 0})
    engine.drain()
    assert world.run(run_id).status == "completed"
    engine.execute(*dead)  # the old worker wakes up; nothing may change
    assert len(world.bills(CLEAN.number)) == 1
    with world.platform.db.session() as session:
        steps = [s.step for s in session.query(StepRun).filter_by(run_id=run_id)]
    assert steps.count("read") == 1  # finished work is not repeated


def test_concurrent_workers_process_each_run_once(world):
    bolts = CLEAN.lines[0]
    small = [
        CLEAN.but(number=f"DF/9{i}", lines=(replace(bolts, quantity=Decimal(100 + i)),))
        for i in range(6)
    ]
    runs = [world.send(s, drain=False) for s in small]
    workers = [threading.Thread(target=world.platform.engine.drain) for _ in range(4)]
    [w.start() for w in workers]
    [w.join() for w in workers]
    world.hurry()
    assert {world.run(r).status for r in runs} == {"completed"}
    assert all(len(world.bills(s.number)) == 1 for s in small)
    po = world.erp.get("/erp/purchase-orders", params={"number": "PO-4101"}).json()[0]
    assert po["lines"][0]["billed_quantity"] == str(sum(100 + i for i in range(6)))
    with world.platform.db.session() as session:
        assert audit.verify(session)["ok"]


def test_a_po_billed_meanwhile_sends_the_invoice_back_through_the_checks(world):
    """Two invoices each fit the receipt alone, but not together."""
    engine = world.platform.engine
    run_id = world.send(CLEAN, drain=False)  # 2,000 of 3,000 received
    claimed = engine.claim()
    while world.run(run_id).step_index < 7:
        engine._execute_step(*claimed)
    line = {"po_line": 1, "billed_before": "0", "quantity": "1500"}
    world.erp.post(
        "/erp/bills", headers={"Idempotency-Key": "other"},
        json={"vendor_id": "V001", "number": "OTHER-1", "date": "2026-11-13",
              "po_number": "PO-4101", "lines": [line], "total": 1, "taxable": 1, "tax": 0},
    ).raise_for_status()  # fmt: skip
    engine.execute(*claimed)
    run = world.run(run_id)
    assert (run.status, run.epoch) == ("waiting", 2)
    assert "QTY_EXCEEDS_RECEIPT" in world.codes(run_id)
    assert world.bills(CLEAN.number) == []


# -- audit ------------------------------------------------------------------------------


def test_audit_rows_cannot_be_changed(world):
    world.send(CLEAN)
    for statement in ("UPDATE audit_events SET actor='x'", "DELETE FROM audit_events"):
        with pytest.raises(DatabaseError), world.platform.db.session() as session:
            session.execute(text(statement))


def test_tampering_behind_the_triggers_is_detected(world):
    world.send(CLEAN)
    postgres = world.platform.db.engine.dialect.name == "postgresql"
    drop = (
        "DROP TRIGGER audit_guard ON audit_events" if postgres else "DROP TRIGGER audit_no_update"
    )
    with world.platform.db.session() as session:
        assert audit.verify(session)["ok"]
        session.execute(text(drop))
        session.execute(text("UPDATE audit_events SET actor='someone else' WHERE seq=4"))
    with world.platform.db.session() as session:
        result = audit.verify(session)
    assert (result["ok"], result["broken_at"]) == (False, 4)


def test_every_decision_records_the_policy_in_force(world):
    run_id = world.send(CLEAN)
    with world.platform.db.session() as session:
        event = session.query(AuditEvent).filter_by(run_id=run_id, action="invoice.routed").one()
    assert event.detail["policy_hash"] == world.platform.services.policy.fingerprint


# -- reconciliation ---------------------------------------------------------------------


def test_uncertain_bank_matches_wait_for_a_person(world):
    from finpilot.controls import approvals
    from finpilot.security import Principal

    run_id = world.platform.start("bank_reconciliation", "Bank", {}, "asha")
    world.platform.engine.drain()

    def reconciled():
        rows = world.erp.get("/bank/transactions").json()
        return {t["id"] for t in rows if t["reconciled"]}

    assert world.run(run_id).status == "waiting"
    assert reconciled() == {"TXN-1", "TXN-2", "TXN-3", "TXN-4", "TXN-6"}
    with world.platform.db.session() as session:
        approval = session.query(Approval).filter_by(run_id=run_id).one()
        approvals.decide(
            session, world.platform.engine, world.platform.services.policy, approval.id,
            Principal("rohan", "approver"), "approve", "",
        )  # fmt: skip
    world.platform.engine.drain()
    assert world.run(run_id).status == "completed"
    assert "TXN-5" in reconciled()


def test_msme_vendors_are_due_within_45_days(world):
    spec = seed.clean_invoice("PO-4105", "SOI/900", date(2026, 11, 1), [5, 0])
    world.send(spec)  # contract terms say 60 days
    assert world.bills("SOI/900")[0]["due_date"] == "2026-12-16"
