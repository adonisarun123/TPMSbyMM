"""Storage limitation: what the daily retention job removes, and what it must never touch."""

from datetime import timedelta

from sqlalchemy import func, select

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import AuditLog, Call, ConsentEvent, Message, OtpChallenge, WebhookEvent
from mmpms.worker.handlers import dispatch
from tests.conftest import tick
from tests.helpers import book_online, verify_phone
from tests.test_telephony import inbound_call


def _count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_old_sign_in_codes_and_handled_webhooks_are_removed_and_the_run_is_audited(client):
    book_online(client)  # a sign-in code, consent, messages
    now = timeutil.now()
    with session_scope() as session:
        payload = {"from": "+919876543210", "text": "my results?"}
        session.add_all([
            WebhookEvent(provider="mock-whatsapp", event_key="handled", payload=payload, received_at=now,
                         processed_at=now),
            WebhookEvent(provider="mock-whatsapp", event_key="gave-up", payload=payload, received_at=now, attempts=5),
            WebhookEvent(provider="mock-whatsapp", event_key="stuck", payload=payload, received_at=now,
                         attempts=1),  # still being retried: must survive
        ])
    kept = {"consent": _count(ConsentEvent), "messages": _count(Message)}
    dispatch({"type": "retention"})
    assert _count(OtpChallenge) == 1  # too recent to go

    timeutil.clock.advance(timedelta(days=31))
    tick()
    verify_phone(client, "+919811122233")  # a fresh code, which stays
    dispatch({"type": "retention"})
    with session_scope() as session:
        assert session.scalars(select(OtpChallenge.phone)).all() == ["+919811122233"]
        assert session.scalars(select(WebhookEvent.event_key)).all() == ["stuck"]
        [run] = session.scalars(select(AuditLog).where(AuditLog.action == "retention.run")
                                .order_by(AuditLog.id.desc()).limit(1)).all()
        assert run.details["sign_in_codes"] == 1 and run.details["days"]["recordings"] == 180
    # What the hospital must keep is untouched.
    assert {"consent": _count(ConsentEvent), "messages": _count(Message)} == kept


def test_recordings_past_retention_are_marked_expired_and_no_longer_offered(client):
    from tests.conftest import staff_headers

    book_online(client)
    call = inbound_call(client)
    supervisor = staff_headers(client, "SUPERVISOR")
    assert client.post(f"/api/calls/{call.id}/recording", headers=supervisor).status_code == 200

    timeutil.clock.advance(timedelta(days=179))
    dispatch({"type": "retention"})
    with session_scope() as session:
        assert session.get(Call, call.id).recording_status == "stored"  # day 179: still kept

    timeutil.clock.advance(timedelta(days=2))
    dispatch({"type": "retention"})
    with session_scope() as session:
        expired = session.get(Call, call.id)
        assert (expired.recording_status, expired.recording_key) == ("expired", None)
        assert expired.recording_sha256  # the record of what existed stays
    supervisor = staff_headers(client, "SUPERVISOR")
    assert client.post(f"/api/calls/{call.id}/recording", headers=supervisor).status_code == 404
    patient_calls = client.get(f"/api/patients/{call.patient_id}/calls", headers=supervisor).json()
    assert patient_calls[0]["has_recording"] is False and patient_calls[0]["recording_expired"] is True
