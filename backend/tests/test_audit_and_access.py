import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from mmpms import audit
from mmpms.audit import SYSTEM
from mmpms.db import get_engine, session_scope
from mmpms.infra import get_audit_store
from mmpms.models import AuditLog, StaffUser
from mmpms.services import audit_export
from tests.conftest import staff_headers
from tests.helpers import book_online


def test_audit_log_cannot_be_changed_or_deleted():
    with session_scope() as session:
        audit.record(session, SYSTEM, "test.entry")
    for statement in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"):
        with pytest.raises(DBAPIError, match="append-only"), get_engine().begin() as connection:
            connection.execute(text(statement))


def test_consent_history_cannot_be_rewritten(client):
    book_online(client)
    with pytest.raises(DBAPIError, match="append-only"), get_engine().begin() as connection:
        connection.execute(text("UPDATE consent_events SET action = 'withdrawn'"))


def test_export_seals_batches_and_detects_tampering(client):
    book_online(client)
    store = get_audit_store()
    first = audit_export.export_next_batch(store)
    assert first is not None and first.row_count > 0
    assert audit_export.export_next_batch(store) is None  # nothing new yet

    with session_scope() as session:
        audit.record(session, SYSTEM, "test.later")
    second = audit_export.export_next_batch(store)
    assert second is not None and second.batch_no == 2
    assert audit_export.verify_chain(store).ok

    store.objects[first.key][-1] = store.objects[first.key][-1].replace(b"otp.requested", b"otp.forged")
    report = audit_export.verify_chain(store)
    assert not report.ok
    assert "batch 1 file does not match its hash" in report.problems


def test_export_never_skips_a_slow_transaction():
    store = get_audit_store()
    slow = get_engine().connect()
    slow_tx = slow.begin()
    slow.execute(text("INSERT INTO audit_logs (actor_type, action) VALUES ('system', 'slow.entry')"))

    with session_scope() as session:  # a faster transaction commits first
        audit.record(session, SYSTEM, "fast.entry")
    # The slow transaction is still open, so neither entry can be sealed yet.
    assert audit_export.export_next_batch(store) is None

    slow_tx.commit()
    slow.close()
    batch = audit_export.export_next_batch(store)
    assert batch is not None and batch.row_count == 2


def test_requests_need_a_signed_in_staff_member(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_roles_limit_what_staff_can_see(client):
    assert client.get("/api/patients", params={"q": "Ravi"},
                      headers=staff_headers(client, "AUDITOR")).status_code == 403
    assert client.get("/api/audit", headers=staff_headers(client, "AGENT")).status_code == 403
    assert client.get("/api/patients", params={"q": "Ravi"},
                      headers=staff_headers(client, "ADMIN")).status_code == 403
    assert client.get("/api/audit", headers=staff_headers(client, "AUDITOR")).status_code == 200


def test_disabled_staff_are_blocked_immediately(client):
    headers = staff_headers(client, "AGENT")
    assert client.get("/api/me", headers=headers).status_code == 200
    with session_scope() as session:
        session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one().is_active = False
    assert client.get("/api/me", headers=headers).status_code == 401


def test_viewing_a_patient_is_audited_and_phone_is_masked(client):
    patient_name = "Ravi Kumar"
    book_online(client, name=patient_name)
    headers = staff_headers(client, "AGENT")
    found = client.get("/api/patients", params={"q": "ravi"}, headers=headers).json()
    assert found[0]["phones_masked"] == ["•••••••••3210"]
    detail = client.get(f"/api/patients/{found[0]['id']}", headers=headers).json()
    assert detail["contacts"][0]["verified"] is True
    with session_scope() as session:
        views = session.scalars(select(AuditLog).where(AuditLog.action == "patient.viewed")).all()
        assert len(views) == 1 and str(views[0].patient_id) == found[0]["id"]


def test_staff_books_reschedules_and_cancels(client):
    booked = book_online(client)
    patient_id = client.get("/api/patients", params={"q": "Ravi"},
                            headers=staff_headers(client, "FRONT_DESK")).json()[0]["id"]
    headers = staff_headers(client, "FRONT_DESK")
    detail = client.get(f"/api/patients/{patient_id}", headers=headers).json()
    contact_id = detail["contacts"][0]["contact_point_id"]

    from tests.helpers import doctor_id, slot

    created = client.post("/api/appointments", headers=headers, json={
        "patient_id": patient_id, "contact_point_id": contact_id, "doctor_id": doctor_id("Dr. Neha Kapoor"),
        "starts_at": slot(11)})
    assert created.status_code == 201, created.text
    assert created.json()["source"] == "desk"

    moved = client.post(f"/api/appointments/{created.json()['id']}/reschedule", headers=headers,
                        json={"starts_at": slot(12)})
    assert moved.status_code == 200, moved.text
    cancelled = client.post(f"/api/appointments/{booked['response'].json()['id']}/cancel", headers=headers,
                            json={"reason": "patient called to cancel"})
    assert cancelled.json()["status"] == "cancelled"


def test_audit_check_rereads_only_new_files_after_a_clean_check(client, monkeypatch):
    book_online(client)
    store = get_audit_store()
    audit_export.export_next_batch(store)
    assert audit_export.verify_chain(store).batches_checked == 1

    monkeypatch.setattr(audit_export, "SAMPLE_OLDER_BATCHES", 0)
    with session_scope() as session:
        audit.record(session, SYSTEM, "test.later")
    audit_export.export_next_batch(store)
    report = audit_export.verify_chain(store)
    assert report.ok and report.batches_checked == 1  # batch 2 only; batch 1 was checked yesterday
