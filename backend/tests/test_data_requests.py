from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from mmpms import timeutil
from mmpms.config import Settings
from mmpms.db import session_scope
from mmpms.models import AuditLog, Patient
from tests.conftest import staff_headers, tick
from tests.helpers import book_online, slot, verify_phone


def _patients(client, headers):
    return client.get("/public/data-requests/patients", headers=headers).json()


def _ask(client, headers, kind="access", patient_id=None, details="Please send me what you hold about me"):
    return client.post("/public/data-requests", headers=headers,
                       json={"kind": kind, "patient_id": patient_id, "details": details})


def test_patient_asks_for_their_data_and_sees_it_once_released(client):
    booked = book_online(client)
    headers = booked["headers"]
    [ravi] = _patients(client, headers)
    asked = _ask(client, headers, patient_id=ravi["id"])
    assert asked.status_code == 201, asked.text
    request = asked.json()
    assert request["reference"].startswith("DR") and request["status"] == "open"
    assert request["due_at"].startswith((timeutil.now() + timedelta(days=30)).date().isoformat())
    assert client.get(f"/public/data-requests/{request['id']}/data", headers=headers).status_code == 409

    officer = staff_headers(client, "AUDITOR")
    [listed] = client.get("/api/data-requests", headers=officer).json()
    assert listed["kind"] == "access" and listed["relation"] == "self" and listed["patient_mrn"].startswith("P")
    assert "full_name" not in listed  # the officer sees the request, not the patient record
    decided = client.post(f"/api/data-requests/{request['id']}/decision", headers=officer,
                          json={"status": "done", "resolution": "Your data is ready to view on the website."})
    assert decided.status_code == 200 and decided.json()["status"] == "done"

    mine = client.get("/public/data-requests", headers=headers).json()
    assert mine[0]["resolution"].startswith("Your data") and mine[0]["data_available_until"]
    data = client.get(f"/public/data-requests/{request['id']}/data", headers=headers).json()
    assert data["patient"]["full_name"] == "Ravi Kumar"
    assert data["appointments"][0]["department"] == "General Medicine"
    assert {c["channel"] for c in data["consent_history"]} == {"whatsapp", "sms"}
    with session_scope() as session:
        assert session.scalars(select(AuditLog).where(AuditLog.action == "data_request.data_viewed")).one()

    stranger = verify_phone(client, "+919811122233")
    assert client.get(f"/public/data-requests/{request['id']}/data", headers=stranger).status_code == 404
    timeutil.clock.advance(timedelta(days=31))
    headers = verify_phone(client, "+919876543210")
    assert client.get(f"/public/data-requests/{request['id']}/data", headers=headers).json()["error"]["code"] == \
        "expired"


def test_requests_name_a_patient_on_this_phone_except_grievances(client):
    headers = book_online(client)["headers"]
    other = book_online(client, phone="+919811122233", name="Meera Iyer", dob="1990-01-01", at=slot(11))
    [meera] = _patients(client, other["headers"])
    assert _ask(client, headers, patient_id=meera["id"]).status_code == 403
    assert _ask(client, headers, kind="erasure").status_code == 400
    grievance = _ask(client, headers, kind="grievance", details="I was kept waiting two hours on Monday")
    assert grievance.status_code == 201 and grievance.json()["patient_name"] is None


def test_one_phone_can_have_only_a_few_open_requests(client):
    headers = book_online(client)["headers"]
    for n in range(5):
        assert _ask(client, headers, kind="grievance", details=f"Complaint number {n}").status_code == 201
    assert _ask(client, headers, kind="grievance", details="One complaint too many").status_code == 429


def test_only_the_officer_decides_and_closed_requests_stay_closed(client):
    headers = book_online(client)["headers"]
    request_id = _ask(client, headers, kind="grievance", details="The parking is always full").json()["id"]
    url = f"/api/data-requests/{request_id}/decision"
    assert client.post(url, headers=staff_headers(client, "SUPERVISOR"), json={"status": "done",
                       "resolution": "noted"}).status_code == 403
    officer = staff_headers(client, "AUDITOR")
    assert client.post(url, headers=officer, json={"status": "done"}).status_code == 400  # no resolution
    assert client.post(url, headers=officer, json={"status": "in_progress"}).json()["status"] == "in_progress"
    assert client.post(url, headers=officer, json={"status": "rejected",
                       "resolution": "Parking is run by the city, not the hospital."}).status_code == 200
    again = client.post(url, headers=officer, json={"status": "in_progress"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "request_closed"


def test_desk_logs_a_correction_and_fixes_the_name(client):
    book_online(client, name="Ravi Kumaar")
    desk = staff_headers(client, "FRONT_DESK")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=desk).json()[0]
    contact_id = client.get(f"/api/patients/{patient['id']}", headers=desk).json()["contacts"][0]["contact_point_id"]
    logged = client.post(f"/api/patients/{patient['id']}/data-requests", headers=desk,
                         json={"kind": "correction", "contact_point_id": contact_id,
                               "details": "Name is spelt Ravi Kumar, not Kumaar"})
    assert logged.status_code == 201 and logged.json()["channel"] == "desk"
    reference = logged.json()["reference"]

    fixed = client.patch(f"/api/patients/{patient['id']}", headers=desk,
                         json={"full_name": "Ravi  Kumar", "reason": reference})
    assert fixed.status_code == 204
    with session_scope() as session:
        assert session.get(Patient, patient["id"]).full_name == "Ravi Kumar"
        entry = session.scalars(select(AuditLog).where(AuditLog.action == "patient.corrected")).one()
        assert entry.details == {"fields": ["full_name"], "reason": reference}
    assert client.patch(f"/api/patients/{patient['id']}", headers=desk,
                        json={"full_name": "Ravi Kumar", "reason": reference}).status_code == 400  # no change
    timeline = client.get(f"/api/patients/{patient['id']}/timeline", headers=desk)
    assert timeline.status_code == 200
    assert any(item["kind"] == "data_request" and reference in item["summary"] for item in timeline.json())


def test_a_correction_cant_blank_the_name_and_spacing_alone_is_no_change(client):
    book_online(client)
    desk = staff_headers(client, "FRONT_DESK")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=desk).json()[0]
    blank = client.patch(f"/api/patients/{patient['id']}", headers=desk, json={"full_name": "   ", "reason": "typo"})
    assert blank.status_code == 400
    spaced = client.patch(f"/api/patients/{patient['id']}", headers=desk,
                          json={"full_name": "  Ravi   Kumar ", "reason": "typo"})
    assert spaced.status_code == 400 and "nothing to change" in spaced.json()["error"]["message"]
    with session_scope() as session:
        assert session.get(Patient, patient["id"]).full_name == "Ravi Kumar"
        assert not session.scalars(select(AuditLog).where(AuditLog.action == "patient.corrected")).all()


def test_correcting_or_logging_for_a_restricted_record_needs_break_glass(client):
    book_online(client, doctor="Dr. Sameer Joshi")  # Psychiatry
    agent = staff_headers(client, "AGENT")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=agent).json()[0]
    response = client.patch(f"/api/patients/{patient['id']}", headers=agent,
                            json={"preferred_language": "hi", "reason": "patient asked"})
    assert response.status_code == 403
    psychiatrist = staff_headers(client, "DOCTOR", email="psychiatrist@mmpms.local")  # treats them: no restriction
    contact_id = client.get(f"/api/patients/{patient['id']}", headers=psychiatrist).json()["contacts"][0][
        "contact_point_id"]
    logged = client.post(f"/api/patients/{patient['id']}/data-requests", headers=agent,
                         json={"kind": "access", "contact_point_id": contact_id,
                               "details": "Wants a copy of the record"})
    assert logged.status_code == 403 and logged.json()["error"]["code"] == "restricted_record"


def test_merging_records_moves_their_data_requests(client):
    headers = book_online(client, name="Ravi Kumar", at=slot(10))["headers"]
    book_online(client, name="Ravi Kumaar", at=slot(11))  # a typo made a second record on the same phone
    patients = {p["full_name"]: p["id"] for p in _patients(client, headers)}
    asked = _ask(client, headers, patient_id=patients["Ravi Kumaar"]).json()
    supervisor = staff_headers(client, "SUPERVISOR")
    merged = client.post(f"/api/patients/{patients['Ravi Kumaar']}/merge", headers=supervisor,
                         json={"into_patient_id": patients["Ravi Kumar"]})
    assert merged.status_code == 200, merged.text

    timeline = client.get(f"/api/patients/{patients['Ravi Kumar']}/timeline", headers=supervisor).json()
    assert any(item["kind"] == "data_request" and asked["reference"] in item["summary"] for item in timeline)
    [listed] = client.get("/api/data-requests", headers=staff_headers(client, "AUDITOR")).json()
    assert listed["patient_id"] == patients["Ravi Kumar"] and listed["relation"] == "self"


def test_overdue_requests_raise_an_alarm(client, caplog):
    from mmpms.worker.handlers import dispatch

    headers = book_online(client)["headers"]
    _ask(client, headers, kind="grievance", details="Nobody answered the phone")
    dispatch({"type": "data_requests_due"})
    assert not any("DATA_REQUEST_OVERDUE" in r.getMessage() for r in caplog.records)
    timeutil.clock.advance(timedelta(days=31))
    tick()
    dispatch({"type": "data_requests_due"})
    assert sum("DATA_REQUEST_OVERDUE" in r.getMessage() for r in caplog.records) == 1
    [listed] = client.get("/api/data-requests", headers=staff_headers(client, "AUDITOR")).json()
    assert listed["overdue"] is True


def test_due_days_cannot_exceed_the_90_day_ceiling():
    with pytest.raises(ValidationError):
        Settings(data_request_due_days=120)
