"""SMS through Exotel: sending on DLT templates, delivery reports, and a gateway that refuses."""

from datetime import timedelta

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import Appointment, CallTask, Message, OtpChallenge, WebhookEvent
from mmpms.providers import ProviderError, get_sms
from mmpms.providers.exotel_sms import ExotelSms
from tests.conftest import drain_queue, tick
from tests.helpers import book_online
from tests.test_settings import _production

TOKEN = "sms-webhook-secret-for-tests"


def _exotel(handler=None):
    sms = ExotelSms("hospital1", "key", "token", "api.in.exotel.com", "CTYHSP", "1101234567890123456", TOKEN,
                    "https://api.hospital.example/")
    if handler:
        sms._http = httpx.Client(transport=httpx.MockTransport(handler))
    return sms


def test_an_sms_goes_on_its_dlt_template_with_a_delivery_report_link():
    sent = []

    def handler(request):
        sent.append((request.url, dict(httpx.QueryParams(request.content.decode()))))
        return httpx.Response(200, json={"SMSMessage": {"Sid": f"SM{len(sent)}", "Status": "queued"}})

    sms = _exotel(handler)
    first = sms.send("+919876543210", "1107161234567890123", "Your appointment is confirmed")
    code = sms.send("+919876543210", "1107169999999999999", "123456 is your code", urgent=True)
    assert (first.provider_message_id, code.provider_message_id) == ("SM1", "SM2")
    (url, form), (_, otp) = sent
    assert str(url) == "https://api.in.exotel.com/v1/Accounts/hospital1/Sms/send.json"
    assert form == {"From": "CTYHSP", "To": "+919876543210", "Body": "Your appointment is confirmed",
                    "DltEntityId": "1101234567890123456", "DltTemplateId": "1107161234567890123",
                    "StatusCallback": f"https://api.hospital.example/webhooks/sms?token={TOKEN}"}
    assert otp["Priority"] == "high" and "Priority" not in form  # only codes jump the queue


@pytest.mark.parametrize("response, code", [
    (httpx.Response(400, json={"RestException": {"Status": 400, "Message": "Template mismatch"}}), "exotel_400"),
    (httpx.Response(200, json={"unexpected": True}), "exotel_200"),
    (httpx.Response(500, text="<html>oops</html>"), "exotel_500"),
])
def test_a_refused_sms_is_an_error_the_callers_already_handle(response, code):
    with pytest.raises(ProviderError) as refused:
        _exotel(lambda request: response).send("+919876543210", "1107161234567890123", "text")
    assert refused.value.code == code


def test_exotels_reason_is_logged_without_the_patients_number(caplog):
    refusal = httpx.Response(400, json={"RestException": {"Status": 400, "Message": "Invalid To +919876543210"}})
    with pytest.raises(ProviderError):
        _exotel(lambda request: refusal).send("+919876543210", "1107161234567890123", "text")
    [line] = [r.getMessage() for r in caplog.records if "Exotel refused" in r.getMessage()]
    assert "9876543210" not in line and line.endswith("Invalid To +••••••••3210")


def test_an_unreachable_gateway_is_an_error_too():
    def handler(request):
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(ProviderError) as refused:
        _exotel(handler).send("+919876543210", "1107161234567890123", "text")
    assert refused.value.code == "exotel_unreachable"


def test_delivery_reports_are_read_conservatively():
    sms = _exotel()
    assert sms.verify_signature(b"", {}, {"token": TOKEN}) and not sms.verify_signature(b"", {}, {"token": "x"})
    assert not sms.verify_signature(b"", {}, None)
    for on_the_way in ("queued", "sending", "submitted", "sent"):  # "sent" may not mean delivered: left as sent
        assert sms.parse_webhook({"SmsSid": "SM1", "Status": on_the_way}) == []
    [delivered] = sms.parse_webhook({"SmsSid": "SM1", "Status": "delivered"})
    [dnd] = sms.parse_webhook({"SmsSid": "SM2", "Status": "failed", "DetailedStatus": "FAILED_DND"})
    [old_dnd] = sms.parse_webhook({"SmsSid": "SM3", "Status": "failed-dnd"})
    [expired] = sms.parse_webhook({"SmsSid": "SM4", "Status": "expired"})
    assert (delivered.status, delivered.error_code) == ("delivered", None)
    assert (dnd.status, dnd.error_code) == ("failed", "FAILED_DND") and old_dnd.error_code == "FAILED_DND"
    assert expired.status == "undelivered"
    assert sms.parse_webhook({"Status": "failed"}) == []  # no message to attach it to


@pytest.mark.parametrize("as_multipart", [False, True])
def test_a_failed_reminder_sms_puts_the_patient_on_the_call_list(client, monkeypatch, as_multipart):
    from mmpms.api.routers import webhooks

    monkeypatch.setattr(webhooks, "get_sms", lambda: _exotel())
    book_online(client)
    with session_scope() as session:
        appointment = session.scalars(select(Appointment)).one()
        session.add(Message(direction="outbound", channel="sms", contact_point_id=appointment.contact_point_id,
                            patient_id=appointment.patient_id, appointment_id=appointment.id, status="sent",
                            purpose="appointment_reminders", provider_message_id="SM77"))
    report = {"SmsSid": "SM77", "Status": "failed", "DetailedStatus": "FAILED_DND", "To": "09876543210"}
    assert client.post("/webhooks/sms", params={"token": "wrong"}, data=report).status_code == 401
    if as_multipart:  # Exotel may send either kind of form
        response = client.post("/webhooks/sms", params={"token": TOKEN},
                               files={k: (None, v) for k, v in report.items()})
    else:
        response = client.post("/webhooks/sms", params={"token": TOKEN}, data=report)
    assert response.status_code == 200 and response.json() == {"stored": 1}
    drain_queue()
    with session_scope() as session:
        message = session.scalars(select(Message).where(Message.provider_message_id == "SM77")).one()
        assert (message.status, message.error_code) == ("failed", "FAILED_DND")
        assert session.scalars(select(CallTask.reason)).one() == "reminder_unreached"


def test_a_report_that_beats_its_message_is_tried_again_not_dropped(client, monkeypatch):
    from mmpms.api.routers import webhooks

    monkeypatch.setattr(webhooks, "get_sms", lambda: _exotel())
    book_online(client)
    failed = {"SmsSid": "SM88", "Status": "failed", "DetailedStatus": "FAILED_DLT_TEMPLATE"}
    assert client.post("/webhooks/sms", params={"token": TOKEN}, data=failed).json() == {"stored": 1}
    drain_queue()  # the send that will save SM88 hasn't committed yet
    with session_scope() as session:
        [event] = session.scalars(select(WebhookEvent)).all()
        assert (event.processed_at, event.attempts) == (None, 0)  # waiting, not failed
        appointment = session.scalars(select(Appointment)).one()
        session.add(Message(direction="outbound", channel="sms", contact_point_id=appointment.contact_point_id,
                            patient_id=appointment.patient_id, appointment_id=appointment.id, status="sent",
                            purpose="appointment_reminders", provider_message_id="SM88"))
    timeutil.clock.advance(timedelta(minutes=3))
    tick()  # the sweep tries it again
    with session_scope() as session:
        assert session.scalars(select(Message.status).where(Message.provider_message_id == "SM88")).one() == "failed"
        assert session.scalars(select(CallTask.reason)).one() == "reminder_unreached"

    # A report whose message never appears (a sign-in code's) is let go after 5 minutes, with no alarm.
    code = {"SmsSid": "SM99", "Status": "delivered"}
    client.post("/webhooks/sms", params={"token": TOKEN}, data=code)
    drain_queue()
    timeutil.clock.advance(timedelta(minutes=6))
    tick()
    with session_scope() as session:
        event = session.scalars(select(WebhookEvent).where(WebhookEvent.event_key.contains("SM99"))).one()
        assert event.processed_at is not None and event.attempts == 0


def test_sign_in_codes_are_urgent_and_a_refused_one_is_a_clear_error(client, monkeypatch):
    assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 200
    assert get_sms().sent[-1].payload["urgent"] is True  # type: ignore[attr-defined]

    from mmpms.services import otp

    def slow_gateway(request):  # it may still have sent the SMS; we can't tell
        raise httpx.ReadTimeout("no answer", request=request)

    monkeypatch.setattr(otp, "get_sms", lambda: _exotel(slow_gateway))
    for _ in range(3):
        refused = client.post("/public/otp", json={"phone": "+919811122233"})
        assert refused.status_code == 503 and "couldn't send a code" in refused.json()["error"]["message"]
    # Failed sends still count, so a slow gateway can't be used to send codes without limit.
    assert client.post("/public/otp", json={"phone": "+919811122233"}).status_code == 429
    with session_scope() as session:
        failed = session.scalars(select(OtpChallenge).where(OtpChallenge.phone == "+919811122233")).all()
        assert len(failed) == 3 and all(c.expires_at <= c.created_at for c in failed)  # none can be used


def test_production_sms_through_exotel_needs_the_sender_and_entity():
    with pytest.raises(ValidationError, match="EXOTEL_API_TOKEN"):
        _production(exotel_api_token="")  # calls go through Exotel too: no credentials, no start
    with pytest.raises(ValidationError, match="EXOTEL_SMS_SENDER"):
        _production(sms_provider="exotel", allow_mock_providers=False)
    ready = _production(sms_provider="exotel", exotel_sms_sender="CTYHSP", sms_dlt_entity_id="1101234567890123456",
                        whatsapp_provider="meta", telephony_provider="exotel", allow_mock_providers=False)
    assert ready.sms_provider == "exotel"  # no mock left, so no MMPMS_ALLOW_MOCK_PROVIDERS needed
