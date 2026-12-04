import json
import threading
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from mmpms import timeutil
from mmpms.api.main import create_app
from mmpms.audit import SYSTEM
from mmpms.db import get_engine, session_scope
from mmpms.infra import get_queue, get_recording_store
from mmpms.models import AccessGrant, AuditLog, Call, CallTask, ContactPoint, StaffUser
from mmpms.providers.factory import get_telephony
from mmpms.services import consent, presence
from tests.conftest import drain_queue, staff_headers, tick
from tests.helpers import TUESDAY, book_online, doctor_id, slot

TOKEN = "dev-telephony-webhook-token"
PATIENT_PHONE = "+919876543210"
AGENT_PHONE = "+919800000002"


def call_event(client, stage, **event):
    event.setdefault("id", f"{stage}-{event['call_id']}")
    event.setdefault("kind", stage)
    response = client.post(f"/webhooks/telephony/{stage}", params={"token": TOKEN}, json={"events": [event]})
    assert response.status_code == 200, response.text
    drain_queue()
    return response.json()


def staff_id(email):
    with session_scope() as session:
        return session.scalars(select(StaffUser.id).where(StaffUser.email == email)).one()


def inbound_call(client, call_id="c1", recording=True):
    call_event(client, "incoming", call_id=call_id, **{"from": PATIENT_PHONE, "to": "+911234567890", "ivr": "1"})
    call_event(client, "answered", call_id=call_id, agent_phone=AGENT_PHONE)
    call_event(client, "completed", call_id=call_id, status="completed", duration=95,
               recording_url=f"https://mock-telephony.local/recordings/{call_id}.mp3" if recording else None)
    tick()  # the worker fetches the recording
    with session_scope() as session:
        return session.scalars(select(Call).where(Call.provider_call_id == call_id)).one()


# ------------------------------------------------------------------ inbound calls
def test_inbound_call_pops_the_patient_for_the_agent_who_answers(client):
    book_online(client)
    agent = staff_id("agent@mmpms.local")
    pubsub = presence.valkey().pubsub()
    pubsub.subscribe(presence.CHANNEL)
    pubsub.get_message(timeout=1)  # subscription confirmation

    call_event(client, "incoming", call_id="c1", **{"from": PATIENT_PHONE, "ivr": "1"})
    call_event(client, "answered", call_id="c1", agent_phone=AGENT_PHONE)

    pops = []
    for _ in range(10):
        message = pubsub.get_message(timeout=1)
        if message and message["type"] == "message":
            data = json.loads(message["data"])
            if data["payload"].get("type") == "screen_pop":
                pops.append(data)
    assert len(pops) == 1 and pops[0]["staff_id"] == str(agent)
    pop = pops[0]["payload"]
    assert pop["phone_masked"].endswith("3210") and PATIENT_PHONE not in json.dumps(pop)
    assert [p["name"] for p in pop["patients"]] == ["Ravi Kumar"]
    assert presence.get_status(agent) == "busy"


def test_completed_call_stores_the_recording_and_deletes_the_provider_copy(client):
    book_online(client)
    call = inbound_call(client)
    assert (call.status, call.duration_seconds, call.recording_status) == ("completed", 95, "stored")
    stored = get_recording_store().get(call.recording_key)
    assert stored.startswith(b"ID3MOCK-AUDIO") and len(call.recording_sha256) == 64
    assert get_telephony().deleted == ["c1"]  # type: ignore[attr-defined]
    assert presence.get_status(call.agent_staff_id) == "wrap_up"

    timeutil.clock.advance(timedelta(seconds=50))
    presence.valkey().set(presence.STARTED, 0)  # past the restart grace period
    tick()
    assert presence.get_status(call.agent_staff_id) == "available"


def test_recordings_are_only_fetched_from_the_provider(client):
    call_event(client, "incoming", call_id="c9", **{"from": PATIENT_PHONE})
    call_event(client, "completed", call_id="c9", status="completed",
               recording_url="http://169.254.169.254/latest/meta-data/")
    tick()
    with session_scope() as session:
        call = session.scalars(select(Call).where(Call.provider_call_id == "c9")).one()
        assert call.recording_status == "failed"
    assert get_recording_store().objects == {}  # type: ignore[attr-defined]


@pytest.mark.parametrize("url", [
    "https://mock-telephony.local/recordings/c1.mp3",
])
def test_recording_urls_on_the_allowed_list_are_accepted(url):
    from mmpms.services.calls import _allowed_recording_url

    assert _allowed_recording_url(url)


@pytest.mark.parametrize("url", [
    "https://mock-telephony.local@169.254.169.254/recordings/c1.mp3",  # user part looks like the host
    "https://mock-telephony.local.evil.example/recordings/c1.mp3",
    "https://mock-telephony.local:8443/recordings/c1.mp3",
    "https://mock-telephony.local/recordings/../admin",
    "https://mock-telephony.local/recordings/%2e%2e/admin",
    "https://mock-telephony.local/recordingsevil/c1.mp3",
    "http://mock-telephony.local/recordings/c1.mp3",
    "https://mock-telephony.local\\@169.254.169.254/recordings/c1.mp3",  # a backslash browsers read as /
])
def test_recording_urls_that_only_look_allowed_are_refused(url):
    from mmpms.services.calls import _allowed_recording_url

    assert not _allowed_recording_url(url)


def test_answered_event_matches_the_agent_by_provider_agent_id(client):
    book_online(client)
    agent = staff_id("agent@mmpms.local")
    with session_scope() as session:
        session.get(StaffUser, agent).telephony_agent_id = "exo-agent-17"
    call_event(client, "incoming", call_id="c11", **{"from": PATIENT_PHONE, "ivr": "1"})
    call_event(client, "answered", call_id="c11", agent_phone="exo-agent-17")
    with session_scope() as session:
        assert session.scalars(select(Call.agent_staff_id).where(Call.provider_call_id == "c11")).one() == agent
    assert presence.get_status(agent) == "busy"


def test_telephony_webhooks_need_the_token_and_are_stored_once(client):
    body = {"events": [{"id": "x1", "kind": "incoming", "call_id": "c2", "from": PATIENT_PHONE}]}
    assert client.post("/webhooks/telephony/incoming", json=body).status_code == 401
    assert client.post("/webhooks/telephony/incoming", params={"token": "wrong"}, json=body).status_code == 401
    assert client.post("/webhooks/telephony/incoming", params={"token": TOKEN}, json=body).json() == {"stored": 1}
    assert client.post("/webhooks/telephony/incoming", params={"token": TOKEN}, json=body).json() == {"stored": 0}


def test_exotel_passthru_parameters_are_understood():
    from mmpms.providers.telephony import ExotelTelephony

    exotel = ExotelTelephony("sid", "key", "token", "api.in.exotel.com", "+911234567890", TOKEN)
    [event] = exotel.parse("completed", {"CallSid": "abc", "CallFrom": "09876543210", "Status": "no-answer",
                                         "DialCallDuration": "0", "RecordingUrl": "", "digits": '"2"'})
    assert (event.kind, event.status, event.from_phone, event.ivr_choice) == ("completed", "no_answer",
                                                                             "09876543210", "2")
    assert event.recording_url is None


# ------------------------------------------------------------------ click-to-call
def test_click_to_call_rings_the_agent_first_and_hides_the_number(client):
    book_online(client)
    headers = staff_headers(client, "AGENT")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=headers).json()[0]
    contact = client.get(f"/api/patients/{patient['id']}", headers=headers).json()["contacts"][0]
    response = client.post("/api/calls", headers=headers,
                           json={"patient_id": patient["id"], "contact_point_id": contact["contact_point_id"]})
    assert response.status_code == 201, response.text
    assert PATIENT_PHONE not in response.text and response.json()["phone_masked"].endswith("3210")
    [placed] = get_telephony().connected  # type: ignore[attr-defined]
    assert (placed["agent"], placed["patient"]) == (AGENT_PHONE, PATIENT_PHONE)
    assert f"token={TOKEN}" in placed["callback"]

    call_event(client, "completed", call_id=placed["call_id"], status="no_answer")
    with session_scope() as session:
        assert session.scalars(select(CallTask.reason)).one() == "outbound_unanswered"


def test_click_to_call_needs_a_staff_phone(client):
    book_online(client)
    with session_scope() as session:
        session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one().phone = None
    headers = staff_headers(client, "AGENT")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=headers).json()[0]
    contact = client.get(f"/api/patients/{patient['id']}", headers=headers).json()["contacts"][0]
    response = client.post("/api/calls", headers=headers,
                           json={"patient_id": patient["id"], "contact_point_id": contact["contact_point_id"]})
    assert response.status_code == 400


# ------------------------------------------------------------------ playback
def test_playback_is_audited_before_the_link_is_issued(client):
    book_online(client)
    call = inbound_call(client)
    response = client.post(f"/api/calls/{call.id}/recording", headers=staff_headers(client, "SUPERVISOR"))
    assert response.status_code == 200, response.text
    assert response.json()["expires_in_seconds"] == 300 and response.json()["url"].startswith("memory://recordings/")
    with session_scope() as session:
        played = session.scalars(select(AuditLog).where(AuditLog.action == "recording.played")).one()
        assert played.entity_id == str(call.id)


def test_agents_hear_only_their_own_recent_calls(client):
    book_online(client)
    call = inbound_call(client)  # answered by agent@
    own = client.post(f"/api/calls/{call.id}/recording", headers=staff_headers(client, "AGENT"))
    assert own.status_code == 200
    other = client.post(f"/api/calls/{call.id}/recording",
                        headers=staff_headers(client, "AGENT", email="agent2@mmpms.local"))
    assert other.status_code == 403
    assert client.post(f"/api/calls/{call.id}/recording",
                       headers=staff_headers(client, "DOCTOR")).status_code == 403
    timeutil.clock.advance(timedelta(days=8))
    assert client.post(f"/api/calls/{call.id}/recording",
                       headers=staff_headers(client, "AGENT")).status_code == 403


# ------------------------------------------------------------------ break-glass
def _sensitive_patient(client):
    book_online(client, doctor="Dr. Sameer Joshi")  # Psychiatry is a sensitive department
    headers = staff_headers(client, "AGENT")
    return client.get("/api/patients", params={"q": "Ravi"}, headers=headers).json()[0], headers


def test_sensitive_records_need_break_glass(client):
    patient, headers = _sensitive_patient(client)
    assert patient["restricted"] is True
    denied = client.get(f"/api/patients/{patient['id']}", headers=headers)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "restricted_record"
    # Doctors of that department can open it without a grant.
    psychiatrist = staff_headers(client, "DOCTOR", email="psychiatrist@mmpms.local")
    assert client.get(f"/api/patients/{patient['id']}", headers=psychiatrist).status_code == 200


def test_break_glass_needs_a_fresh_sign_in_and_expires(client):
    patient, headers = _sensitive_patient(client)
    timeutil.clock.advance(timedelta(minutes=10))  # signed in 10 minutes ago: too old
    reason = {"reason_code": "patient_on_line", "reason_text": "Patient asking about tomorrow's visit"}
    stale = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers, json=reason)
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"

    headers = staff_headers(client, "AGENT")  # sign in again
    granted = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers, json=reason)
    assert granted.status_code == 201, granted.text
    assert client.get(f"/api/patients/{patient['id']}", headers=headers).status_code == 200
    with session_scope() as session:
        view = session.scalars(select(AuditLog).where(AuditLog.action == "patient.viewed")).one()
        assert str(view.grant_id) == granted.json()["id"]

    timeutil.clock.advance(timedelta(minutes=31))
    headers = staff_headers(client, "AGENT")
    assert client.get(f"/api/patients/{patient['id']}", headers=headers).status_code == 403


def test_break_glass_is_reviewed_and_the_grant_cannot_be_rewritten(client):
    patient, headers = _sensitive_patient(client)
    grant = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers,
                        json={"reason_code": "emergency_treatment", "reason_text": "Patient collapsed at reception"})
    auditor = staff_headers(client, "AUDITOR")
    pending = client.get("/api/break-glass", headers=auditor).json()
    assert [g["id"] for g in pending] == [grant.json()["id"]]
    reviewed = client.post(f"/api/break-glass/{grant.json()['id']}/review", headers=auditor,
                           json={"outcome": "justified", "note": "Confirmed with the duty doctor"})
    assert reviewed.json()["review_status"] == "justified"
    assert client.get("/api/break-glass", headers=headers).status_code == 403  # agents can't review

    with pytest.raises(DBAPIError, match="only the review"), get_engine().begin() as connection:
        connection.execute(text("UPDATE access_grants SET expires_at = expires_at + interval '1 day'"))


def test_lists_hide_which_sensitive_department_a_patient_attends(client):
    _sensitive_patient(client)
    book_online(client, phone="+919811111111", name="Meera Shah", at=slot(11))  # General Medicine
    day = {"day": TUESDAY}
    desk = client.get("/api/appointments", params=day, headers=staff_headers(client, "FRONT_DESK")).json()
    hidden = next(a for a in desk if a["patient_name"] == "Ravi Kumar")
    assert hidden["restricted"] is True and hidden["doctor_id"] is None
    assert "Psychiatry" not in str(desk) and "Sameer" not in str(desk)
    assert next(a for a in desk if a["patient_name"] == "Meera Shah")["department_name"] == "General Medicine"
    # Asking for the psychiatrist's own list doesn't reveal it either.
    by_doctor = client.get("/api/appointments", params={**day, "doctor_id": doctor_id("Dr. Sameer Joshi")},
                           headers=staff_headers(client, "FRONT_DESK")).json()
    assert by_doctor == []

    psychiatrist = staff_headers(client, "DOCTOR", email="psychiatrist@mmpms.local")
    own = client.get("/api/appointments", params=day, headers=psychiatrist).json()
    assert next(a for a in own if a["patient_name"] == "Ravi Kumar")["department_name"] == "Psychiatry"


def test_admins_and_auditors_cannot_break_glass(client):
    patient, _ = _sensitive_patient(client)
    for role in ("ADMIN", "AUDITOR"):
        response = client.post(f"/api/patients/{patient['id']}/break-glass", headers=staff_headers(client, role),
                               json={"reason_code": "other", "reason_text": "just looking around"})
        assert response.status_code == 403


# ------------------------------------------------------------------ presence
def test_silent_agents_go_offline_and_exotel_is_told(client):
    agent = staff_id("agent@mmpms.local")
    assert presence.connected(agent) == "away"
    presence.set_status(agent, "available")
    messages = get_queue().receive(max_messages=10)
    assert {"type": "agent_availability", "staff_id": str(agent), "available": True} in [m.body for m in messages]
    for m in messages:
        from mmpms.worker.handlers import dispatch

        dispatch(m.body)
    assert get_telephony().availability == {"agent-agent": True}  # type: ignore[attr-defined]

    presence.valkey().set(presence.STARTED, 0)
    timeutil.clock.advance(timedelta(seconds=61))
    tick()
    drain_queue()
    assert presence.get_status(agent) == "offline"
    assert get_telephony().availability == {"agent-agent": False}  # type: ignore[attr-defined]


def test_presence_sweep_waits_after_a_valkey_restart():
    agent = presence.uuid.uuid4()
    presence.valkey().zadd(presence.HEARTBEAT, {str(agent): 0})
    presence.valkey().hset(presence.STATUS, str(agent), "available")
    assert presence.sweep()["grace"] == 1  # no start marker: just set it and wait
    assert presence.get_status(agent) == "available"


def test_agent_websocket_signs_in_and_receives_presence_changes():
    with TestClient(create_app()) as client:
        token = staff_headers(client, "AGENT")["Authorization"].split()[1]
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_json({"type": "auth", "token": token})
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["status"] == "away"
            ws.send_json({"type": "status", "status": "available"})
            received: list[dict] = []
            reader = threading.Thread(target=lambda: received.append(ws.receive_json()), daemon=True)
            reader.start()
            reader.join(timeout=5)
            assert received and received[0] == {"type": "presence", "staff_id": received[0]["staff_id"],
                                                "status": "available"}


def test_websocket_refuses_without_a_token_and_for_doctors():
    with TestClient(create_app()) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_json({"type": "auth", "token": "nope"})
            with pytest.raises(Exception):  # noqa: B017 - closed by the server
                ws.receive_json()
        doctor = staff_headers(client, "DOCTOR")["Authorization"].split()[1]
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_json({"type": "auth", "token": doctor})
            with pytest.raises(Exception):  # noqa: B017
                ws.receive_json()


def test_access_grants_table_is_reachable(client):
    with session_scope() as session:
        assert session.scalars(select(AccessGrant)).all() == []


def test_lost_hang_up_does_not_leave_the_agent_stuck(client):
    book_online(client)
    agent = staff_id("agent@mmpms.local")
    call_event(client, "incoming", call_id="c7", **{"from": PATIENT_PHONE})
    call_event(client, "answered", call_id="c7", agent_phone=AGENT_PHONE)
    assert presence.get_status(agent) == "busy"
    presence.valkey().set(presence.STARTED, 0)

    timeutil.clock.advance(timedelta(minutes=30))
    tick()
    assert presence.get_status(agent) == "busy"  # still genuinely on the call

    timeutil.clock.advance(timedelta(hours=4))  # the hang-up webhook never arrived
    tick()
    with session_scope() as session:
        assert session.scalars(select(Call.status).where(Call.provider_call_id == "c7")).one() == "failed"
    assert presence.get_status(agent) == "away"


def test_disabled_agent_socket_is_closed_even_if_the_client_stays_silent():
    from mmpms.config import get_settings

    get_settings().ws_recheck_seconds = 1
    try:
        with TestClient(create_app()) as client:
            token = staff_headers(client, "AGENT")["Authorization"].split()[1]
            with client.websocket_connect("/ws/agent") as ws:
                ws.send_json({"type": "auth", "token": token})
                assert ws.receive_json()["type"] == "hello"
                with session_scope() as session:
                    agent = session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one()
                    agent.is_active = False
                outcome: list[str] = []

                def wait_for_close() -> None:
                    try:
                        ws.receive_json()
                        outcome.append("message")
                    except Exception:  # noqa: BLE001 - closed by the server
                        outcome.append("closed")

                reader = threading.Thread(target=wait_for_close, daemon=True)
                reader.start()
                reader.join(timeout=8)
                assert outcome == ["closed"]
    finally:
        get_settings().ws_recheck_seconds = 30


def test_a_supervisor_gets_their_own_presence_change_once():
    import asyncio
    from types import SimpleNamespace

    from mmpms.api.routers.realtime import Hub
    from mmpms.roles import Role

    class Socket:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send_json(self, data: dict) -> None:
            self.sent.append(data)

    hub, socket = Hub(), Socket()
    supervisor = SimpleNamespace(id=presence.uuid.uuid4(), role=Role.SUPERVISOR)
    hub.add(supervisor, socket)
    pubsub = presence.valkey().pubsub()
    pubsub.subscribe(presence.CHANNEL)
    pubsub.get_message(timeout=1)  # subscription confirmation
    presence.set_status(supervisor.id, "available")
    published = [m for m in (pubsub.get_message(timeout=1) for _ in range(3)) if m and m["type"] == "message"]
    assert len(published) == 1
    asyncio.run(hub.deliver(json.loads(published[0]["data"])))
    assert socket.sent == [{"type": "presence", "staff_id": str(supervisor.id), "status": "available"}]


def test_timeline_shows_consent_changes_made_on_a_shared_phone(client):
    book_online(client, name="Ravi Kumar", dob="1985-04-12", at=slot(10))
    with session_scope() as session:
        contact = session.scalars(select(ContactPoint).where(ContactPoint.value == PATIENT_PHONE)).one()
        # A STOP from the family phone, not tied to any one patient.
        consent.record(session, contact_point_id=contact.id, channel="whatsapp", purpose="appointment_reminders",
                       action="withdrawn", source="whatsapp", actor=SYSTEM, patient_id=None)
    headers = staff_headers(client, "AGENT")
    patient = client.get("/api/patients", params={"q": "Ravi"}, headers=headers).json()[0]
    timeline = client.get(f"/api/patients/{patient['id']}/timeline", headers=headers).json()
    assert any(item["kind"] == "consent" and "withdrawn" in item["summary"] for item in timeline)
