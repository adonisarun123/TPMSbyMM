import json
from datetime import timedelta

from sqlalchemy import select

from mmpms import timeutil
from mmpms.audit import SYSTEM
from mmpms.db import session_scope
from mmpms.models import Appointment, CallTask, Message, ScheduledJob, WebhookEvent
from mmpms.providers import get_sms, get_whatsapp
from mmpms.providers.mock import sign
from mmpms.services import booking
from tests.conftest import MONDAY_10AM, drain_queue, tick
from tests.helpers import book_online, slot


def _whatsapp_sent():
    return get_whatsapp().sent  # type: ignore[attr-defined]


def _sms_sent():
    # The first SMS of every booking is the OTP; leave those out.
    return [s for s in get_sms().sent if not s.payload["dlt_template_id"].startswith("DLT-PLACEHOLDER-OTP")]  # type: ignore[attr-defined]


def _simulate(client, channel, events):
    response = client.post(f"/dev/simulate/{channel}", json={"events": events})
    assert response.status_code == 200, response.text
    drain_queue()
    return response.json()


def test_confirmation_goes_by_whatsapp_then_sms_if_not_delivered(client):
    book_online(client)
    tick()
    assert len(_whatsapp_sent()) == 1
    sent = _whatsapp_sent()[0]
    assert sent.payload["template"] == "booking_confirmation_v1"
    assert sent.payload["variables"][0] == "Ravi"
    assert _sms_sent() == []

    timeutil.clock.advance(timedelta(minutes=15))
    tick()
    assert len(_sms_sent()) == 1
    with session_scope() as session:
        whatsapp = session.scalars(select(Message).where(Message.channel == "whatsapp")).one()
        assert whatsapp.fallback_state == "sms_sent"


def test_cancelling_the_visit_settles_the_sms_check(client):
    # The SMS check is called off with the visit, so the message must not show as still waiting for one.
    book_online(client)
    tick()
    with session_scope() as session:
        appointment = session.scalars(select(Appointment)).one()
        booking.cancel(session, appointment, SYSTEM, "patient called to cancel")
    timeutil.clock.advance(timedelta(minutes=15))
    tick()
    assert _sms_sent() == []
    with session_scope() as session:
        whatsapp = session.scalars(select(Message).where(Message.channel == "whatsapp")).one()
        assert whatsapp.fallback_state == "not_needed"
        job = session.scalars(select(ScheduledJob).where(ScheduledJob.kind == "fallback_check")).one()
        assert job.status == "cancelled"


def test_dev_outbox_names_the_template(client):
    book_online(client)
    tick()
    latest = client.get("/dev/outbox").json()[0]
    assert latest["direction"] == "outbound"
    assert (latest["channel"], latest["template"]) == ("whatsapp", "booking_confirmation")


def test_delivered_whatsapp_means_no_sms(client):
    book_online(client)
    tick()
    message_id = _whatsapp_sent()[0].provider_message_id
    _simulate(client, "whatsapp", [{"type": "status", "id": "s1", "message_id": message_id, "status": "delivered"}])
    timeutil.clock.advance(timedelta(minutes=15))
    tick()
    assert _sms_sent() == []
    with session_scope() as session:
        message = session.scalars(select(Message).where(Message.provider_message_id == message_id)).one()
        assert (message.status, message.fallback_state) == ("delivered", "not_needed")


def test_number_not_on_whatsapp_gets_sms_straight_away(client):
    book_online(client, phone="+919876500000")
    tick()
    assert _whatsapp_sent() == []
    assert len(_sms_sent()) == 1


def test_statuses_only_move_forward(client):
    book_online(client)
    tick()
    message_id = _whatsapp_sent()[0].provider_message_id
    _simulate(client, "whatsapp", [
        {"type": "status", "id": "a", "message_id": message_id, "status": "read"},
        {"type": "status", "id": "b", "message_id": message_id, "status": "sent"},
        {"type": "status", "id": "c", "message_id": message_id, "status": "failed"},
    ])
    with session_scope() as session:
        assert session.scalars(select(Message.status).where(Message.provider_message_id == message_id)).one() == "read"


def test_sensitive_department_is_never_named(client):
    book_online(client, doctor="Dr. Sameer Joshi")
    tick()
    variables = _whatsapp_sent()[0].payload["variables"]
    assert "Wellness Clinic" in variables
    assert not any("Psychiatry" in v for v in variables)


def test_confirm_button_confirms_and_stops_reminders(client):
    appointment_id = book_online(client)["response"].json()["id"]
    timeutil.clock.set(MONDAY_10AM.replace(hour=19, minute=30))  # the 2-hour reminder, pulled to 19:30
    tick()
    reminder = next(s for s in _whatsapp_sent() if s.payload["template"] == "appointment_reminder_v1")
    assert reminder.payload["buttons"] == ["confirm", "reschedule"]

    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-1", "from": "+919876543210",
                                    "button_payload": "confirm", "context_message_id": reminder.provider_message_id}])
    with session_scope() as session:
        assert session.get(Appointment, appointment_id).status == "confirmed"
    assert "confirmed" in _whatsapp_sent()[-1].payload["text"]


def test_reschedule_button_goes_to_the_call_list(client):
    book_online(client)
    timeutil.clock.set(MONDAY_10AM.replace(hour=19, minute=30))
    tick()
    reminder = next(s for s in _whatsapp_sent() if s.payload["template"] == "appointment_reminder_v1")
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-1", "from": "+919876543210",
                                    "button_payload": "reschedule",
                                    "context_message_id": reminder.provider_message_id}])
    with session_scope() as session:
        task = session.scalars(select(CallTask)).one()
        assert task.reason == "reschedule_request"


def test_stop_withdraws_whatsapp_consent_and_reminders_fall_back_to_sms(client):
    book_online(client, at=slot(11))
    tick()  # confirmation by WhatsApp
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-1", "from": "+919876543210", "text": " stop "}])
    assert "no longer" in _whatsapp_sent()[-1].payload["text"]

    whatsapp_before = len(_whatsapp_sent())
    timeutil.clock.set(MONDAY_10AM.replace(day=8, hour=9))  # Tuesday 09:00: the 2-hour reminder
    tick()
    assert len(_whatsapp_sent()) == whatsapp_before
    assert any(s.payload["dlt_template_id"] == "DLT-PLACEHOLDER-REMIND-EN" for s in _sms_sent())


def test_withdrawing_every_channel_cancels_pending_reminders(client):
    booked = book_online(client)
    appointment_id = booked["response"].json()["id"]
    for channel in ("whatsapp", "sms"):
        response = client.post("/public/consents", headers=booked["headers"],
                               json={"channel": channel, "purpose": "appointment_reminders", "action": "withdrawn"})
        assert response.status_code == 200
    with session_scope() as session:
        reminder = session.scalars(select(ScheduledJob).where(ScheduledJob.appointment_id == appointment_id,
                                                              ScheduledJob.kind == "send_reminder")).one()
        assert (reminder.status, reminder.result) == ("cancelled", "consent withdrawn")


def test_free_text_lands_in_the_agent_inbox(client):
    book_online(client)
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-9", "from": "+919876543210",
                                    "text": "Can I bring my reports?"}])
    from tests.conftest import staff_headers

    inbox = client.get("/api/inbox", headers=staff_headers(client, "AGENT")).json()
    assert [i["text"] for i in inbox] == ["Can I bring my reports?"]
    assert inbox[0]["reply_window_open"] is True


def test_webhook_needs_a_valid_signature_and_is_stored_once(client):
    body = json.dumps({"events": [{"type": "status", "id": "dup-1", "message_id": "x", "status": "sent"}]}).encode()
    bad = client.post("/webhooks/whatsapp", content=body, headers={"X-Mock-Signature": "nope"})
    assert bad.status_code == 401

    good = {"X-Mock-Signature": sign("dev-whatsapp-webhook-secret", body), "Content-Type": "application/json"}
    assert client.post("/webhooks/whatsapp", content=body, headers=good).json() == {"stored": 1}
    assert client.post("/webhooks/whatsapp", content=body, headers=good).json() == {"stored": 0}
    with session_scope() as session:
        assert len(session.scalars(select(WebhookEvent)).all()) == 1


def test_sms_failure_adds_patient_to_call_list(client):
    book_online(client, whatsapp=False, sms=True)
    tick()
    sms_id = _sms_sent()[0].provider_message_id
    _simulate(client, "sms", [{"type": "status", "id": "d1", "message_id": sms_id, "status": "undelivered"}])
    with session_scope() as session:
        assert session.scalars(select(CallTask.reason)).one() == "reminder_unreached"


def test_after_24_hours_only_the_follow_up_template_can_be_sent(client):
    from tests.conftest import staff_headers

    book_online(client)
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-20", "from": "+919876543210",
                                    "text": "Is the clinic open on Sunday?"}])
    headers = staff_headers(client, "AGENT")
    message_id = client.get("/api/inbox", headers=headers).json()[0]["message_id"]
    early = client.post(f"/api/inbox/{message_id}/follow-up", headers=headers)
    assert early.status_code == 409 and early.json()["error"]["code"] == "reply_window_open"

    timeutil.clock.advance(timedelta(hours=25))
    headers = staff_headers(client, "AGENT")
    late_reply = client.post(f"/api/inbox/{message_id}/reply", headers=headers, json={"text": "Yes"})
    assert late_reply.json()["error"]["code"] == "reply_window_closed"
    assert client.post(f"/api/inbox/{message_id}/follow-up", headers=headers).status_code == 204
    sent = _whatsapp_sent()[-1]
    assert sent.payload["template"] == "conversation_followup_v1" and sent.payload["variables"][0] == "Ravi"
    assert client.get("/api/inbox", headers=headers).json() == []


def test_no_follow_up_after_stop(client):
    from tests.conftest import staff_headers

    book_online(client)
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-21", "from": "+919876543210", "text": "hello"}])
    _simulate(client, "whatsapp", [{"type": "inbound", "id": "in-22", "from": "+919876543210", "text": "STOP"}])
    headers = staff_headers(client, "AGENT")
    message_id = client.get("/api/inbox", headers=headers).json()[0]["message_id"]
    timeutil.clock.advance(timedelta(hours=25))
    response = client.post(f"/api/inbox/{message_id}/follow-up", headers=staff_headers(client, "AGENT"))
    assert response.status_code == 409 and response.json()["error"]["code"] == "consent_withdrawn"


def test_a_failing_webhook_event_is_retried_five_times_then_left_alone(caplog):
    from mmpms.worker.handlers import sweep_unprocessed_webhooks

    with session_scope() as session:
        event = WebhookEvent(provider="meta_whatsapp", event_key="broken-1",
                             payload={"kind": "status", "not_a_status_field": 1})
        session.add(event)
        session.flush()
        event_id = event.id
    for _ in range(8):
        timeutil.clock.advance(timedelta(minutes=3))
        sweep_unprocessed_webhooks()
    with session_scope() as session:
        row = session.get(WebhookEvent, event_id)
        assert row is not None and row.processed_at is None
        assert row.attempts == 5 and row.error
    assert sum("WEBHOOK_EVENT_GAVE_UP" in r.getMessage() for r in caplog.records) == 1
