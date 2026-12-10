from datetime import timedelta

import pytest
from sqlalchemy import func, select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import Appointment, ConsentEvent, Department, OtpChallenge, Patient, PatientContact, ScheduledJob
from mmpms.providers import get_sms
from tests.conftest import IST
from tests.helpers import TUESDAY, book_online, doctor_id, slot, verify_phone


def test_patient_books_online_with_otp_and_consent(client):
    result = book_online(client)
    assert result["response"].status_code == 201, result["response"].text
    body = result["response"].json()
    assert body["status"] == "booked"
    assert body["doctor_name"] == "Dr. Asha Rao"

    with session_scope() as session:
        appointment = session.get(Appointment, body["id"])
        assert appointment.source == "web"
        consents = session.scalars(select(ConsentEvent.channel).where(ConsentEvent.action == "granted")).all()
        assert sorted(consents) == ["sms", "whatsapp"]
        jobs = session.scalars(select(ScheduledJob).where(ScheduledJob.appointment_id == appointment.id)).all()
        kinds = sorted(j.kind for j in jobs)
        # Booked Monday 10:00 for Tuesday 10:00: the 24-hour reminder would be due now, so only the
        # confirmation and the 2-hour reminder are planned.
        assert kinds == ["booking_confirmation", "send_reminder"]
        reminder = next(j for j in jobs if j.kind == "send_reminder")
        local = reminder.run_at.astimezone(IST)
        # 08:00 is before sending hours, so it is pulled back to 19:30 the evening before.
        assert (local.date().isoformat(), local.hour, local.minute) == ("2026-12-07", 19, 30)


def test_slot_cannot_be_booked_twice(client):
    assert book_online(client)["response"].status_code == 201
    second = book_online(client, phone="+919811122233", name="Meera Iyer", dob="1990-01-01")
    assert second["response"].status_code == 409
    assert second["response"].json()["error"]["code"] == "slot_unavailable"


def test_booked_slot_disappears_from_availability(client):
    before = client.get("/public/slots", params={"doctor_id": doctor_id("Dr. Asha Rao"), "day": TUESDAY}).json()
    assert slot(10) in [_as_ist(s["starts_at"]) for s in before]
    book_online(client)
    after = client.get("/public/slots", params={"doctor_id": doctor_id("Dr. Asha Rao"), "day": TUESDAY}).json()
    assert len(after) == len(before) - 1
    assert slot(10) not in [_as_ist(s["starts_at"]) for s in after]


def _as_ist(value: str) -> str:
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(IST).isoformat()


def test_wrong_otp_attempts_are_counted_and_limited(client):
    challenge = client.post("/public/otp", json={"phone": "+919876543210"}).json()
    for _ in range(5):
        response = client.post("/public/otp/verify", json={"challenge_id": challenge["challenge_id"], "code": "000001"})
        assert response.status_code == 400
    with session_scope() as session:
        assert session.get(OtpChallenge, challenge["challenge_id"]).attempts == 5
    response = client.post("/public/otp/verify", json={"challenge_id": challenge["challenge_id"], "code": "000001"})
    assert "too many" in response.json()["error"]["message"]


def test_otp_requests_are_rate_limited_per_number(client):
    for _ in range(3):
        assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 200
    assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 429


def test_otp_requests_are_capped_per_day_and_raise_an_alarm(client, caplog):
    for n in range(10):
        if n and n % 3 == 0:
            timeutil.clock.advance(timedelta(minutes=11))
        assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 200, n
    timeutil.clock.advance(timedelta(minutes=11))
    refused = client.post("/public/otp", json={"phone": "+919876543210"})
    assert refused.status_code == 429 and "24 hours" in refused.json()["error"]["message"]
    assert any("OTP_DAILY_LIMIT" in r.getMessage() and "3210" in r.getMessage() and "98765" not in r.getMessage()
               for r in caplog.records)
    timeutil.clock.advance(timedelta(days=1))
    assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 200


@pytest.mark.parametrize("phone", ["+447911123456", "+2348031234567", "+911123456789"])  # UK, Nigeria, Delhi landline
def test_codes_go_only_to_indian_mobile_numbers(client, phone):
    response = client.post("/public/otp", json={"phone": phone})
    assert response.status_code == 400 and "Indian mobile" in response.json()["error"]["message"]
    assert get_sms().sent == []  # type: ignore[attr-defined]


def test_shared_phone_keeps_patients_separate(client):
    assert book_online(client, name="Ravi Kumar", dob="1985-04-12", at=slot(10))["response"].status_code == 201
    assert book_online(client, name="Anu Kumar", dob="2016-06-01", at=slot(11),
                       booking_for="child")["response"].status_code == 201
    # Same name and date of birth again: reuses the existing record.
    assert book_online(client, name="ravi  kumar", dob="1985-04-12", at=slot(12))["response"].status_code == 201
    with session_scope() as session:
        assert session.scalar(select(func.count()).select_from(Patient)) == 2
        assert session.scalar(select(func.count()).select_from(PatientContact)) == 2


def test_consent_for_a_child_is_recorded_as_given_by_the_guardian(client):
    assert book_online(client, name="Anu Kumar", dob="2016-06-01", booking_for="child")["response"].status_code == 201
    with session_scope() as session:
        given_by = session.scalars(select(ConsentEvent.given_by)).all()
        assert given_by and set(given_by) == {"guardian"}
        relation = session.scalars(select(PatientContact.relation)).one()
        assert relation == "guardian"


def test_patient_cancels_online_and_reminders_stop(client):
    booked = book_online(client)
    appointment_id = booked["response"].json()["id"]
    mine = client.get("/public/my-appointments", headers=booked["headers"]).json()
    assert [a["id"] for a in mine] == [appointment_id]

    response = client.post(f"/public/appointments/{appointment_id}/cancel", headers=booked["headers"])
    assert response.json()["status"] == "cancelled"
    with session_scope() as session:
        statuses = session.scalars(select(ScheduledJob.status).where(
            ScheduledJob.appointment_id == appointment_id)).all()
        assert set(statuses) == {"cancelled"}


def test_my_bookings_uses_the_public_name_of_a_sensitive_department(client):
    # Anyone holding a shared phone can open My bookings, so it names the department as messages do.
    booked = book_online(client, doctor="Dr. Sameer Joshi")  # Psychiatry, public name "Wellness Clinic"
    mine = client.get("/public/my-appointments", headers=booked["headers"]).json()
    assert [a["department_name"] for a in mine] == ["Wellness Clinic"]
    general = book_online(client, phone="+919811122233")
    assert general["response"].json()["department_name"] == "General Medicine"


def test_other_phone_cannot_cancel_someone_elses_booking(client):
    appointment_id = book_online(client)["response"].json()["id"]
    stranger = verify_phone(client, "+919811122233")
    response = client.post(f"/public/appointments/{appointment_id}/cancel", headers=stranger)
    assert response.status_code == 403


def test_booking_needs_a_verified_phone(client):
    response = client.post("/public/appointments", json={})
    assert response.status_code in (401, 422)


def test_one_phone_can_hold_only_a_few_online_bookings(client):
    first = book_online(client, at=slot(10))
    assert first["response"].status_code == 201
    body = {"doctor_id": doctor_id("Dr. Asha Rao"), "booking_for": "self", "notice_version": "2026-12-v1",
            "patient": {"full_name": "Ravi Kumar", "date_of_birth": "1985-04-12", "sex": "male",
                        "preferred_language": "en"},
            "consent": {"whatsapp": True, "sms": True, "voice": False}}
    for at in (slot(10, 30), slot(11), slot(11, 30)):
        response = client.post("/public/appointments", headers=first["headers"], json={**body, "starts_at": at})
        assert response.status_code == 201, response.text
    refused = client.post("/public/appointments", headers=first["headers"], json={**body, "starts_at": slot(12)})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "booking_limit"


def test_departments_closed_to_online_booking_cannot_be_booked_online(client):
    with session_scope() as session:
        department = session.scalars(select(Department).where(Department.name == "General Medicine")).one()
        department.is_bookable_online = False
        department_id = str(department.id)
    assert client.get("/public/doctors", params={"department_id": department_id}).json() == []
    slots = client.get("/public/slots", params={"doctor_id": doctor_id("Dr. Asha Rao"), "day": TUESDAY})
    assert slots.status_code == 404
    assert book_online(client)["response"].status_code == 404  # Dr. Asha Rao, General Medicine
