from datetime import timedelta

from sqlalchemy import func, select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import Appointment, AuditLog, Call, CallTask, Department, Patient, StaffUser
from mmpms.providers import get_sms, get_whatsapp
from mmpms.providers.factory import get_telephony
from mmpms.services.identity import get_identity
from tests.conftest import MONDAY_10AM, drain_queue, staff_headers, tick
from tests.helpers import TUESDAY, book_online, doctor_id, slot

TOKEN = "dev-telephony-webhook-token"
EVENING = MONDAY_10AM.replace(hour=19, minute=30)  # the 2-hour reminder for Tuesday 10:00, pulled to 19:30


def telephony_event(client, stage, **event):
    event.setdefault("id", f"{stage}-{event['call_id']}-{event.get('step', '')}-{event.get('digits', '')}")
    event.setdefault("kind", stage)
    assert client.post(f"/webhooks/telephony/{stage}", params={"token": TOKEN},
                       json={"events": [event]}).status_code == 200
    drain_queue()


def reminder_call_for(client, when=EVENING, **booking):
    appointment_id = book_online(client, whatsapp=False, voice=True, **booking)["response"].json()["id"]
    timeutil.clock.set(when)
    tick()
    calls = get_telephony().reminder_calls  # type: ignore[attr-defined]
    assert calls, "a reminder call was placed"
    return appointment_id, calls[-1]["call_id"]


def _sms_reminders():
    return [s for s in get_sms().sent if s.payload["dlt_template_id"] == "DLT-PLACEHOLDER-REMIND-EN"]  # type: ignore[attr-defined]


# ------------------------------------------------------------------ automated reminder calls
def test_voice_patients_get_a_call_that_says_only_hospital_date_and_time(client):
    appointment_id, call_id = reminder_call_for(client)
    script = client.get("/webhooks/telephony/script", params={"token": TOKEN, "CallSid": call_id})
    assert script.status_code == 200
    assert "City Hospital" in script.text and "8 Dec" in script.text and "10:00 AM" in script.text
    assert "Ravi" not in script.text and "General Medicine" not in script.text
    assert client.get("/webhooks/telephony/script", params={"CallSid": call_id}).status_code == 401

    telephony_event(client, "keypress", call_id=call_id, digits="1", step="menu")
    with session_scope() as session:
        assert session.get(Appointment, appointment_id).status == "confirmed"


def test_whatsapp_users_are_not_called(client):
    book_online(client, whatsapp=True, voice=True)
    timeutil.clock.set(EVENING)
    tick()
    assert get_telephony().reminder_calls == []  # type: ignore[attr-defined]
    assert any(s.payload["template"] == "appointment_reminder_v1" for s in get_whatsapp().sent)  # type: ignore[attr-defined]


def test_cancelling_needs_the_second_press(client):
    appointment_id, call_id = reminder_call_for(client)
    telephony_event(client, "keypress", call_id=call_id, digits="3", step="menu")
    with session_scope() as session:
        assert session.get(Appointment, appointment_id).status == "booked"
    telephony_event(client, "keypress", call_id=call_id, digits="3", step="confirm_cancel")
    with session_scope() as session:
        assert session.get(Appointment, appointment_id).status == "cancelled"


def test_pressing_2_asks_for_a_call_back(client):
    _, call_id = reminder_call_for(client)
    telephony_event(client, "keypress", call_id=call_id, digits="2", step="menu")
    with session_scope() as session:
        assert session.scalars(select(CallTask.reason)).one() == "reschedule_request"


def test_unanswered_reminder_calls_retry_once_then_send_an_sms(client):
    # Tuesday 12:00 appointment: the 24-hour reminder call goes out Monday at noon, so the retry
    # 30 minutes later is still within calling hours. (A retry that would fall outside them
    # sends the SMS straight away instead.)
    _, first = reminder_call_for(client, when=MONDAY_10AM.replace(hour=12), at=slot(12))
    telephony_event(client, "completed", call_id=first, status="no_answer")
    timeutil.clock.advance(timedelta(minutes=30))
    tick()
    calls = get_telephony().reminder_calls  # type: ignore[attr-defined]
    assert len(calls) == 2 and _sms_reminders() == []

    telephony_event(client, "completed", call_id=calls[-1]["call_id"], status="busy")
    assert len(_sms_reminders()) == 1
    with session_scope() as session:
        attempts = sorted(session.scalars(select(Call.attempt).where(Call.purpose == "reminder")))
        assert attempts == [1, 2]


def test_answered_reminder_without_a_key_counts_as_reached(client):
    _, call_id = reminder_call_for(client)
    telephony_event(client, "completed", call_id=call_id, status="completed", duration=20)
    timeutil.clock.advance(timedelta(minutes=31))
    tick()
    assert len(get_telephony().reminder_calls) == 1 and _sms_reminders() == []  # type: ignore[attr-defined]


# ------------------------------------------------------------------ admin
def test_admin_manages_staff_and_disabling_blocks_at_once(client):
    admin = staff_headers(client, "ADMIN")
    created = client.post("/api/admin/staff", headers=admin, json={
        "email": "New.Agent@Example.in", "full_name": "Nisha Agent", "role": "AGENT", "phone": "98111 22233"})
    assert created.status_code == 201, created.text
    member = created.json()
    assert member["email"] == "new.agent@example.in" and member["phone_masked"].endswith("2233")
    assert ("create", "new.agent@example.in") in get_identity().actions  # type: ignore[attr-defined]

    promoted = client.post(f"/api/admin/staff/{member['id']}", headers=admin, json={"role": "SUPERVISOR"})
    assert promoted.json()["role"] == "SUPERVISOR"
    assert ("role:AGENT->SUPERVISOR", "new.agent@example.in") in get_identity().actions  # type: ignore[attr-defined]

    nisha = staff_headers(client, "SUPERVISOR", email="new.agent@example.in")
    assert client.get("/api/me", headers=nisha).status_code == 200
    assert client.post(f"/api/admin/staff/{member['id']}/disable", headers=admin).json()["is_active"] is False
    assert client.get("/api/me", headers=nisha).status_code == 401
    assert client.post(f"/api/admin/staff/{member['id']}/reset-mfa", headers=admin).status_code == 204


def test_giving_an_account_a_sensitive_departments_records_alerts_the_privacy_officer(client, caplog):
    with session_scope() as session:
        departments = {d.name: str(d.id) for d in session.scalars(select(Department))}
    admin = staff_headers(client, "ADMIN")

    def alerts():
        return [r.getMessage() for r in caplog.records if "SENSITIVE_ACCESS_GRANTED" in r.getMessage()]

    gp = client.post("/api/admin/staff", headers=admin, json={
        "email": "gp@example.in", "full_name": "Dr. Gita", "role": "DOCTOR",
        "department_id": departments["General Medicine"]}).json()
    assert alerts() == []
    client.post(f"/api/admin/staff/{gp['id']}", headers=admin, json={"department_id": departments["Psychiatry"]})
    assert len(alerts()) == 1 and "Psychiatry" in alerts()[0]
    client.post(f"/api/admin/staff/{gp['id']}", headers=admin, json={"full_name": "Dr. Gita Rao"})
    assert len(alerts()) == 1  # no new access, no new alert

    client.post(f"/api/admin/staff/{gp['id']}/disable", headers=admin)
    client.post(f"/api/admin/staff/{gp['id']}/enable", headers=admin)  # their access comes back
    assert len(alerts()) == 2
    client.post("/api/admin/staff", headers=admin, json={
        "email": "new.psych@example.in", "full_name": "Dr. Neel", "role": "DOCTOR",
        "department_id": departments["Psychiatry"]})
    assert len(alerts()) == 3

    client.post(f"/api/admin/departments/{departments['Psychiatry']}", headers=admin, json={
        "name": "Psychiatry", "public_name": "Psychiatry", "is_sensitive": False})
    assert len(alerts()) == 4 and "no longer sensitive" in alerts()[-1]
    with session_scope() as session:
        assert len(session.scalars(select(AuditLog).where(
            AuditLog.action == "staff.sensitive_access_granted")).all()) == 3


def test_admins_cannot_lock_themselves_out_and_others_cannot_admin(client):
    admin = staff_headers(client, "ADMIN")
    me = client.get("/api/me", headers=admin).json()
    assert client.post(f"/api/admin/staff/{me['id']}/disable", headers=admin).status_code == 400
    assert client.get("/api/admin/staff", headers=staff_headers(client, "SUPERVISOR")).status_code == 403
    assert client.get("/api/admin/departments", headers=staff_headers(client, "AUDITOR")).status_code == 403


def test_new_doctor_and_hours_appear_on_the_booking_site(client):
    admin = staff_headers(client, "ADMIN")
    dept = client.post("/api/admin/departments", headers=admin, json={
        "name": "Sexual Health", "is_sensitive": True})
    assert dept.status_code == 400  # needs a neutral public name
    dept = client.post("/api/admin/departments", headers=admin, json={
        "name": "Sexual Health", "public_name": "Outpatient Clinic", "is_sensitive": True}).json()
    doctor = client.post("/api/admin/doctors", headers=admin, json={
        "full_name": "Dr. Kavya Iyer", "department_id": dept["id"]}).json()
    overlapping = [{"weekday": 1, "start_time": "10:00", "end_time": "12:00", "slot_minutes": 20},
                   {"weekday": 1, "start_time": "11:00", "end_time": "13:00", "slot_minutes": 20}]
    assert client.put(f"/api/admin/doctors/{doctor['id']}/schedule", headers=admin, json=overlapping).status_code == 400
    hours = [{"weekday": 1, "start_time": "10:00", "end_time": "11:00", "slot_minutes": 20}]
    assert client.put(f"/api/admin/doctors/{doctor['id']}/schedule", headers=admin, json=hours).status_code == 200

    slots = client.get("/public/slots", params={"doctor_id": doctor["id"], "day": TUESDAY}).json()
    assert [s["local_time"] for s in slots] == ["10:00 AM", "10:20 AM", "10:40 AM"]
    with session_scope() as session:
        assert session.scalar(select(func.count()).select_from(AuditLog)
                              .where(AuditLog.action == "doctor.schedule_replaced")) == 1


# ------------------------------------------------------------------ front desk
def test_attended_and_no_show_only_when_it_makes_sense(client):
    first = book_online(client, at=slot(10))["response"].json()["id"]
    second = book_online(client, at=slot(11), phone="+919811122233", name="Meera Iyer")["response"].json()["id"]
    desk = staff_headers(client, "FRONT_DESK")
    early = client.post(f"/api/appointments/{first}/outcome", headers=desk, json={"outcome": "attended"})
    assert early.status_code == 409  # it's Monday; the visit is on Tuesday

    timeutil.clock.set(MONDAY_10AM.replace(day=8, hour=10, minute=5))
    desk = staff_headers(client, "FRONT_DESK")
    assert client.post(f"/api/appointments/{first}/outcome", headers=desk,
                       json={"outcome": "attended"}).json()["status"] == "completed"
    assert client.post(f"/api/appointments/{second}/outcome", headers=desk,
                       json={"outcome": "no_show"}).status_code == 409  # 11:00 hasn't come yet
    timeutil.clock.set(MONDAY_10AM.replace(day=8, hour=11, minute=30))
    desk = staff_headers(client, "FRONT_DESK")
    assert client.post(f"/api/appointments/{second}/outcome", headers=desk,
                       json={"outcome": "no_show"}).json()["status"] == "no_show"


def test_supervisor_merges_duplicate_records(client):
    book_online(client, name="Ravi Kumar", dob="1985-04-12", at=slot(10))
    book_online(client, name="Ravi Kumaar", dob="1985-04-12", at=slot(11))  # a typo made a second record
    supervisor = staff_headers(client, "SUPERVISOR")
    found = client.get("/api/patients", params={"q": "Ravi"}, headers=supervisor).json()
    keep = next(p for p in found if p["full_name"] == "Ravi Kumar")
    drop = next(p for p in found if p["full_name"] == "Ravi Kumaar")

    assert client.post(f"/api/patients/{drop['id']}/merge", headers=staff_headers(client, "AGENT"),
                       json={"into_patient_id": keep["id"]}).status_code == 403
    merged = client.post(f"/api/patients/{drop['id']}/merge", headers=supervisor, json={"into_patient_id": keep["id"]})
    assert merged.status_code == 200, merged.text

    assert [p["full_name"] for p in client.get("/api/patients", params={"q": "Ravi"}, headers=supervisor).json()] == [
        "Ravi Kumar"]
    old = client.get(f"/api/patients/{drop['id']}", headers=supervisor)
    assert old.status_code == 409 and old.json()["error"]["code"] == "merged"
    with session_scope() as session:
        moved = session.scalars(select(Appointment.patient_id)).all()
        assert {str(p) for p in moved} == {keep["id"]}
        assert session.get(Patient, drop["id"]).merged_into_id is not None


# ------------------------------------------------------------------ sign-ins
def test_each_sign_in_is_audited_once(client):
    headers = staff_headers(client, "AGENT")
    client.get("/api/me", headers=headers)
    client.get("/api/me", headers=headers)
    timeutil.clock.advance(timedelta(hours=2))
    headers = staff_headers(client, "AGENT")  # a new sign-in
    client.get("/api/me", headers=headers)
    with session_scope() as session:
        agent = session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one()
        sign_ins = session.scalars(select(AuditLog).where(AuditLog.action == "auth.signed_in",
                                                          AuditLog.actor_id == str(agent.id))).all()
        assert len(sign_ins) == 2
        assert agent.last_auth_time is not None


def test_doctor_id_helper_still_resolves():
    assert doctor_id("Dr. Asha Rao")


def test_staff_are_relinked_to_a_new_sign_in_pool():
    """After a disaster-recovery rebuild the restored staff rows point at the old region's users."""
    from mmpms.services.identity import DevIdentity
    from mmpms.tools.sync_staff import sync_staff

    new_pool = DevIdentity()
    new_pool.users["agent@mmpms.local"] = "sub-already-in-new-pool"  # one person was created there by hand
    with session_scope() as session:
        session.scalars(select(StaffUser).where(StaffUser.email == "auditor@mmpms.local")).one().is_active = False
    with session_scope() as session:
        report = sync_staff(session, new_pool)
    with session_scope() as session:
        active = session.scalar(select(func.count()).select_from(StaffUser).where(StaffUser.is_active.is_(True)))
        assert (report.created, report.relinked, report.unchanged) == (active - 1, 1, 0)
        agent = session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one()
        assert agent.external_sub == "sub-already-in-new-pool"
        assert ("group:AGENT", "agent@mmpms.local") in new_pool.actions
        assert "auditor@mmpms.local" not in new_pool.users  # disabled staff are not recreated
    with session_scope() as session:
        again = sync_staff(session, new_pool)
    assert (again.created, again.relinked) == (0, 0)
