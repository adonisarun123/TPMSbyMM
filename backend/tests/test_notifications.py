from datetime import datetime, timedelta

from sqlalchemy import select, text

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import Appointment, AuditLog, Department, Message, ScheduledJob, StaffUser
from mmpms.providers import get_sms, get_whatsapp
from tests.conftest import IST, staff_headers, tick
from tests.helpers import TUESDAY, book_online, slot

MONDAY = "2026-12-07"


def _booked(client, **kwargs):
    booked = book_online(client, **kwargs)
    assert booked["response"].status_code == 201, booked["response"].text
    with session_scope() as session:
        appointment = session.get(Appointment, booked["response"].json()["id"])
        assert appointment is not None
        return str(appointment.id), str(appointment.patient_id), str(appointment.contact_point_id)


def _send(client, headers, patient_id, contact_id, key, channels, appointment_id=None, path="send"):
    return client.post(f"/api/notifications/{path}", headers=headers, json={
        "patient_id": patient_id, "contact_point_id": contact_id, "template_key": key, "channels": channels,
        "appointment_id": appointment_id})


def _whatsapp():
    return get_whatsapp().sent  # type: ignore[attr-defined]


# ------------------------------------------------------------------ the send drawer
def test_staff_send_an_approved_template_by_hand(client):
    appointment_id, patient_id, contact_id = _booked(client)
    desk = staff_headers(client, "FRONT_DESK")
    options = client.get("/api/notifications/options", params={"patient_id": patient_id}, headers=desk).json()
    keys = {t["key"]: t for t in options["templates"]}
    assert set(keys) == {"booking_confirmation", "appointment_reminder"}  # follow-ups are for doctors
    assert keys["appointment_reminder"]["needs_appointment"] and keys["appointment_reminder"]["channels"] == [
        "sms", "whatsapp"]
    assert options["contacts"][0]["consented"] == {"appointment_reminders": ["whatsapp", "sms"], "follow_up_care": []}
    assert [a["id"] for a in options["appointments"]] == [appointment_id]

    assert _send(client, desk, patient_id, contact_id, "appointment_reminder", ["whatsapp"]).status_code == 400
    preview = _send(client, desk, patient_id, contact_id, "appointment_reminder", ["whatsapp", "sms"],
                    appointment_id, path="preview").json()
    assert [p["channel"] for p in preview] == ["whatsapp", "sms"]
    assert preview[0]["text"].startswith("Reminder: Ravi, you have an appointment at City Hospital (General Medicine)")

    before = len(_whatsapp())
    sent = _send(client, desk, patient_id, contact_id, "appointment_reminder", ["whatsapp"], appointment_id)
    assert sent.status_code == 200 and sent.json() == [{"channel": "whatsapp", "status": "sent", "error_code": None}]
    record = _whatsapp()[-1]
    assert len(_whatsapp()) == before + 1 and record.payload["template"] == "appointment_reminder_v1"
    assert record.payload["buttons"] == ["confirm", "reschedule"]  # replies still confirm this appointment

    again = _send(client, desk, patient_id, contact_id, "appointment_reminder", ["whatsapp"], appointment_id)
    assert again.status_code == 409 and again.json()["error"]["code"] == "duplicate_send"
    with session_scope() as session:
        message = session.scalars(select(Message).where(Message.sent_by_staff_id.is_not(None))).one()
        desk_id = session.scalars(select(StaffUser.id).where(StaffUser.email == "desk@mmpms.local")).one()
        assert message.sent_by_staff_id == desk_id and str(message.appointment_id) == appointment_id
        entry = session.scalars(select(AuditLog).where(AuditLog.action == "notification.sent_manual")).one()
        assert entry.details["template"] == "appointment_reminder" and str(entry.patient_id) == patient_id
    timeline = client.get(f"/api/patients/{patient_id}/timeline", headers=desk).json()
    assert any("by Deepak Desk" in item["summary"] for item in timeline)


def test_sends_need_consent_the_right_role_and_sending_hours(client):
    appointment_id, patient_id, contact_id = _booked(client, sms=False)
    desk = staff_headers(client, "FRONT_DESK")
    no_sms = _send(client, desk, patient_id, contact_id, "booking_confirmation", ["sms"], appointment_id)
    assert no_sms.status_code == 409 and no_sms.json()["error"]["code"] == "no_consent"
    doctor = staff_headers(client, "DOCTOR")
    assert _send(client, doctor, patient_id, contact_id, "booking_confirmation", ["whatsapp"],
                 appointment_id).status_code == 403
    assert _send(client, desk, patient_id, contact_id, "doctor_delay", ["whatsapp"],
                 appointment_id).status_code == 403  # only through the delay notice
    timeutil.clock.set(datetime(2026, 12, 7, 21, 30, tzinfo=IST))
    desk = staff_headers(client, "FRONT_DESK")  # signed in again: the earlier session has timed out
    late = _send(client, desk, patient_id, contact_id, "booking_confirmation", ["whatsapp"], appointment_id)
    assert late.status_code == 409 and late.json()["error"]["code"] == "outside_sending_hours"


# ------------------------------------------------------------------ post-visit follow-up
def _attend(client, appointment_id):
    timeutil.clock.set(datetime(2026, 12, 8, 10, 30, tzinfo=IST))  # Tuesday, after the 10:00 visit
    response = client.post(f"/api/appointments/{appointment_id}/outcome", headers=staff_headers(client, "FRONT_DESK"),
                           json={"outcome": "attended"})
    assert response.json()["status"] == "completed", response.text


def test_follow_up_goes_out_days_after_a_visit_only_with_its_own_consent(client):
    appointment_id, patient_id, contact_id = _booked(client, follow_up=True)
    tick()  # booking confirmation
    _attend(client, appointment_id)
    with session_scope() as session:
        job = session.scalars(select(ScheduledJob).where(ScheduledJob.kind == "post_visit_follow_up")).one()
        assert timeutil.to_local(job.run_at) == datetime(2026, 12, 11, 11, 0, tzinfo=IST)  # 3 days later, 11:00

    timeutil.clock.set(datetime(2026, 12, 11, 11, 1, tzinfo=IST))
    tick()
    record = _whatsapp()[-1]
    assert record.payload["template"] == "post_visit_followup_v1" and record.payload["variables"][0] == "Ravi"
    with session_scope() as session:
        message = session.scalars(select(Message).where(Message.purpose == "follow_up_care")).one()
        assert str(message.appointment_id) == appointment_id

    # A doctor can also send it by hand, about the completed visit.
    doctor = staff_headers(client, "DOCTOR")
    options = client.get("/api/notifications/options", params={"patient_id": patient_id}, headers=doctor).json()
    assert [(t["key"], t["needs_appointment"]) for t in options["templates"]] == [("post_visit_followup", True)]
    sent = _send(client, doctor, patient_id, contact_id, "post_visit_followup", ["sms"], appointment_id)
    assert sent.status_code == 200, sent.text
    assert "To stop" not in get_sms().sent[-1].payload["text"]  # type: ignore[attr-defined]
    assert "stop these messages" in get_sms().sent[-1].payload["text"]  # type: ignore[attr-defined]
    with session_scope() as session:
        by_hand = session.scalars(select(Message).where(Message.sent_by_staff_id.is_not(None))).one()
        assert str(by_hand.appointment_id) == appointment_id


def test_a_follow_up_by_hand_needs_a_recent_visit(client):
    appointment_id, patient_id, contact_id = _booked(client, follow_up=True)
    doctor = staff_headers(client, "DOCTOR")
    # Its wording names no appointment, but a follow-up is always about one.
    no_visit = _send(client, doctor, patient_id, contact_id, "post_visit_followup", ["whatsapp"])
    assert no_visit.status_code == 400 and "appointment" in no_visit.json()["error"]["message"]
    upcoming = _send(client, doctor, patient_id, contact_id, "post_visit_followup", ["whatsapp"], appointment_id)
    assert upcoming.status_code == 409 and upcoming.json()["error"]["code"] == "appointment_not_eligible"

    _attend(client, appointment_id)
    timeutil.clock.set(datetime(2027, 1, 8, 12, 0, tzinfo=IST))  # 31 days after the visit
    doctor = staff_headers(client, "DOCTOR")
    old = _send(client, doctor, patient_id, contact_id, "post_visit_followup", ["whatsapp"], appointment_id)
    assert old.status_code == 409 and "last 30 days" in old.json()["error"]["message"]


def test_follow_up_is_timed_from_the_visit_not_from_when_it_was_marked(client):
    late_id, _, _ = _booked(client, follow_up=True)  # Tuesday 8 Dec, 10:00
    very_late_id, _, _ = _booked(client, phone="+919811111111", name="Meena Shah", at=slot(11), follow_up=True)
    timeutil.clock.set(datetime(2026, 12, 10, 9, 0, tzinfo=IST))  # marked on Thursday
    desk = staff_headers(client, "FRONT_DESK")
    client.post(f"/api/appointments/{late_id}/outcome", headers=desk, json={"outcome": "attended"})
    timeutil.clock.set(datetime(2026, 12, 14, 9, 0, tzinfo=IST))  # marked six days later
    desk = staff_headers(client, "FRONT_DESK")
    client.post(f"/api/appointments/{very_late_id}/outcome", headers=desk, json={"outcome": "attended"})
    with session_scope() as session:
        jobs = session.scalars(select(ScheduledJob).where(ScheduledJob.kind == "post_visit_follow_up")).all()
        assert [(str(j.appointment_id), timeutil.to_local(j.run_at)) for j in jobs] == [
            (late_id, datetime(2026, 12, 11, 11, 0, tzinfo=IST))]  # three days after the visit; none when too late


def test_a_missing_follow_up_template_is_reported_as_such(client):
    appointment_id, _, _ = _booked(client, follow_up=True)
    _attend(client, appointment_id)
    with session_scope() as session:
        session.execute(text("UPDATE message_templates SET status = 'retired' WHERE key = 'post_visit_followup'"))
    timeutil.clock.set(datetime(2026, 12, 11, 11, 1, tzinfo=IST))
    tick()
    with session_scope() as session:
        job = session.scalars(select(ScheduledJob).where(ScheduledJob.kind == "post_visit_follow_up")).one()
        assert job.status == "skipped" and job.result.startswith("no active follow-up template")


def test_no_follow_up_without_consent_or_after_withdrawal(client):
    appointment_id, _, _ = _booked(client)  # reminders only
    other_id, other_patient, other_contact = _booked(client, phone="+919811111111", name="Meena Shah", at=slot(11),
                                                     follow_up=True)
    tick()
    _attend(client, appointment_id)
    client.post(f"/api/appointments/{other_id}/outcome", headers=staff_headers(client, "FRONT_DESK"),
                json={"outcome": "attended"})
    supervisor = staff_headers(client, "SUPERVISOR")
    for channel in ("whatsapp", "sms"):
        client.post(f"/api/patients/{other_patient}/consents", headers=supervisor, json={
            "contact_point_id": other_contact, "channel": channel, "purpose": "follow_up_care",
            "action": "withdrawn", "source": "phone"})
    sent_before = len(_whatsapp())
    timeutil.clock.set(datetime(2026, 12, 11, 12, 0, tzinfo=IST))
    tick()
    assert len(_whatsapp()) == sent_before
    with session_scope() as session:
        results = session.scalars(select(ScheduledJob.result).where(ScheduledJob.kind == "post_visit_follow_up")).all()
    assert results == ["no follow-up consent", "no follow-up consent"]


# ------------------------------------------------------------------ doctor running late
def _book_today(client):
    _booked(client, at=slot(11, day=MONDAY))  # WhatsApp
    _booked(client, phone="+919811111111", name="Meena Shah", at=slot(11, 30, day=MONDAY), whatsapp=False)  # SMS
    _booked(client, phone="+919822222222", name="Kiran Das", at=slot(12, day=MONDAY), whatsapp=False, sms=False)
    _booked(client, phone="+919833333333", name="Tara Iyer", at=slot(11, day=TUESDAY))  # not today
    tick()


def test_delay_notice_reaches_everyone_still_to_be_seen_in_a_session(client):
    _book_today(client)
    desk = staff_headers(client, "FRONT_DESK")
    overview = client.get("/api/notifications/delay", headers=desk).json()
    assert [d["doctor_name"] for d in overview] == ["Dr. Asha Rao"]
    assert overview[0]["sessions"] == [{"start": "09:30", "end": "13:30", "off_schedule": False, "waiting": 3,
                                        "reachable": 2, "last_notice": None}]
    doctor_id = overview[0]["doctor_id"]

    sent = client.post("/api/notifications/bulk-delay", headers=desk,
                       json={"doctor_id": doctor_id, "session_start": "09:30", "delay_minutes": 30}).json()
    assert sent == {"recipients": 3, "sent": 2, "failed": 0, "not_reached": 1, "not_reached_times": ["12:00 PM"],
                    "failed_times": []}
    assert _whatsapp()[-1].payload["template"] == "doctor_delay_v1" and "30" in _whatsapp()[-1].payload["variables"]
    assert "30 min late" in get_sms().sent[-1].payload["text"]  # type: ignore[attr-defined]

    again = client.post("/api/notifications/bulk-delay", headers=desk,
                        json={"doctor_id": doctor_id, "session_start": "09:30", "delay_minutes": 45})
    assert again.status_code == 409 and again.json()["error"]["code"] == "too_soon"
    timeutil.clock.advance(timedelta(minutes=21))
    assert client.post("/api/notifications/bulk-delay", headers=desk,
                       json={"doctor_id": doctor_id, "session_start": "09:30", "delay_minutes": 45}).status_code == 200
    with session_scope() as session:
        entries = session.scalars(select(AuditLog).where(AuditLog.action == "notification.bulk_sent")).all()
    assert [(e.details["sent"], e.details["not_reached"]) for e in entries] == [(2, 1), (2, 1)]
    assert all(e.patient_id is None for e in entries)  # one entry per notice, with counts


def test_appointments_outside_the_schedule_are_one_session_that_keeps_its_identity(client):
    _book_today(client)
    with session_scope() as session:  # the schedule changed after these were booked
        session.execute(text("DELETE FROM doctor_schedules WHERE weekday = 0"))
    timeutil.clock.set(datetime(2026, 12, 7, 10, 58, tzinfo=IST))
    desk = staff_headers(client, "FRONT_DESK")
    [doctor] = client.get("/api/notifications/delay", headers=desk).json()
    assert doctor["sessions"] == [{"start": "00:00", "end": "23:59", "off_schedule": True, "waiting": 3,
                                   "reachable": 2, "last_notice": None}]
    body = {"doctor_id": doctor["doctor_id"], "session_start": "00:00", "delay_minutes": 30}
    assert client.post("/api/notifications/bulk-delay", headers=desk, json=body).json()["sent"] == 2

    timeutil.clock.set(datetime(2026, 12, 7, 11, 1, tzinfo=IST))  # the 11:00 appointment has passed
    again = client.post("/api/notifications/bulk-delay", headers=desk, json=body)
    assert again.status_code == 409 and again.json()["error"]["code"] == "too_soon"


def test_delay_notice_falls_back_to_sms_when_whatsapp_has_no_version(client):
    _book_today(client)  # the 11:00 patient agreed to WhatsApp and SMS
    with session_scope() as session:
        session.execute(text("UPDATE message_templates SET status = 'retired' "
                             "WHERE key = 'doctor_delay' AND channel = 'whatsapp'"))
    desk = staff_headers(client, "FRONT_DESK")
    doctor_id = client.get("/api/notifications/delay", headers=desk).json()[0]["doctor_id"]
    sms_before = len(get_sms().sent)  # type: ignore[attr-defined]
    sent = client.post("/api/notifications/bulk-delay", headers=desk,
                       json={"doctor_id": doctor_id, "session_start": "09:30", "delay_minutes": 30}).json()
    assert (sent["sent"], sent["not_reached"]) == (2, 1)
    assert len(get_sms().sent) == sms_before + 2  # type: ignore[attr-defined]


def test_delay_notices_stay_within_the_senders_department(client):
    _book_today(client)
    with session_scope() as session:
        desk = session.scalars(select(StaffUser).where(StaffUser.email == "desk@mmpms.local")).one()
        desk.department_id = session.scalars(select(Department.id).where(Department.name == "Paediatrics")).one()
    desk_headers = staff_headers(client, "FRONT_DESK")
    supervisor = staff_headers(client, "SUPERVISOR")
    assert client.get("/api/notifications/delay", headers=desk_headers).json() == []
    doctor_id = client.get("/api/notifications/delay", headers=supervisor).json()[0]["doctor_id"]
    refused = client.post("/api/notifications/bulk-delay", headers=desk_headers,
                          json={"doctor_id": doctor_id, "session_start": "09:30", "delay_minutes": 30})
    assert refused.status_code == 403
    assert client.get("/api/notifications/delay", headers=staff_headers(client, "AGENT")).status_code == 403
    missing = client.post("/api/notifications/bulk-delay", headers=supervisor,
                          json={"doctor_id": doctor_id, "session_start": "16:00", "delay_minutes": 30})
    assert missing.status_code == 404  # no evening session on a Monday with patients waiting
