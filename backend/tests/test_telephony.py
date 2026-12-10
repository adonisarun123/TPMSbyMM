import json
import threading
import time
from datetime import timedelta

import pytest
from fastapi import WebSocketDisconnect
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
    pubsub.subscribe(presence.channel())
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


def test_the_request_log_leaves_out_tokens_and_phone_numbers(client, caplog):
    caplog.set_level("INFO", logger="mmpms.access")
    # Exotel's Passthru sends everything in the query string, our token included.
    response = client.get("/webhooks/telephony/incoming",
                          params={"token": TOKEN, "CallSid": "c50", "CallFrom": "09876543210"})
    assert response.status_code == 200
    lines = [r.getMessage() for r in caplog.records if r.name == "mmpms.access"]
    assert any('"GET /webhooks/telephony/incoming" 200' in line for line in lines), lines
    assert not any(TOKEN in line or "9876543210" in line or "c50" in line for line in lines)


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


def _exotel():
    from mmpms.providers.telephony import ExotelTelephony

    return ExotelTelephony("sid", "key", "token", "api.in.exotel.com", "+911234567890", TOKEN,
                           "https://my.exotel.com/flow/1")


def _fake_users_api(devices, refuse=None, refuse_in_200=False):
    """Exotel's Users API: GET a user with their devices, PUT one device on or off."""
    import httpx

    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.host == "ccm-api.in.exotel.com" and request.headers["authorization"].startswith("Basic ")
        if request.method == "GET":
            assert request.url.path == "/v2/accounts/sid/users/u1" and request.url.params["fields"] == "devices"
            return httpx.Response(200, json={"request_id": "r", "method": "GET", "http_code": 200, "response": {
                "code": 200, "status": "success", "data": {"id": "u1", "devices": devices}}})
        device_id = int(request.url.path.rsplit("/", 1)[1])
        if refuse:
            return httpx.Response(200 if refuse_in_200 else 403, json={"http_code": 403, "response": {
                "code": 403, "status": "failure", "error_data": {"code": refuse, "description": "Device is ON"}}})
        device = next(d for d in devices if d["id"] == device_id)
        device["available"] = json.loads(request.content)["available"]
        return httpx.Response(200, json={"http_code": 200, "response": {"code": 200, "status": "success",
                                                                       "data": device}})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_exotel_switches_the_agents_phone_on_and_their_other_phones_off():
    devices = [
        {"id": 11, "contact_uri": "+919800000001", "type": "tel", "available": True, "verified": True},
        {"id": 12, "contact_uri": "+919800000002", "type": "tel", "available": False, "verified": True},
        {"id": 13, "contact_uri": "sip:aarti", "type": "sip", "available": False, "verified": True},
    ]
    exotel = _exotel()
    exotel._http, seen = _fake_users_api(devices)
    exotel.set_agent_available("u1", True, AGENT_PHONE)
    puts = [(r.url.path.rsplit("/", 1)[1], json.loads(r.content)) for r in seen if r.method == "PUT"]
    assert puts == [("11", {"available": False}), ("12", {"available": True})]  # one phone on at a time

    seen.clear()
    exotel.set_agent_available("u1", True, AGENT_PHONE)  # already on: nothing to change
    assert [r.method for r in seen] == ["GET"]

    exotel.set_agent_available("u1", False, AGENT_PHONE)
    assert [d["available"] for d in devices] == [False, False, False]


def test_a_softphone_left_on_is_reported_not_ignored(caplog):
    from mmpms.providers.telephony import TelephonyError

    devices = [{"id": 12, "contact_uri": "+919800000002", "type": "tel", "available": True, "verified": True},
               {"id": 13, "contact_uri": "sip:aarti", "type": "sip", "available": True, "verified": True}]
    exotel = _exotel()
    exotel._http, _ = _fake_users_api(devices)
    with pytest.raises(TelephonyError, match="SIP softphone"):
        exotel.set_agent_available("u1", True, AGENT_PHONE)  # Exotel would refuse: another device is on
    exotel.set_agent_available("u1", False, AGENT_PHONE)
    assert [d["available"] for d in devices] == [False, True]  # the phone is off; the softphone can't be
    assert any("EXOTEL_SOFTPHONE_ON" in r.getMessage() for r in caplog.records)


def test_exotel_refusals_and_unknown_phones_are_errors_not_guesses():
    from mmpms.providers.telephony import TelephonyError

    devices = [{"id": 11, "contact_uri": "+919800000001", "type": "tel", "available": False, "verified": True},
               {"id": 12, "contact_uri": "+919800000002", "type": "tel", "available": False, "verified": False}]
    exotel = _exotel()
    exotel._http, _ = _fake_users_api(devices)
    with pytest.raises(TelephonyError, match="no phone device matching"):
        exotel.set_agent_available("u1", True, "+919811122233")
    with pytest.raises(TelephonyError, match="no phone device matching"):
        exotel.set_agent_available("u1", True)  # two phones and no number in the PMS: which one?
    with pytest.raises(TelephonyError, match="isn't verified"):
        exotel.set_agent_available("u1", True, AGENT_PHONE)
    exotel._http, _ = _fake_users_api(devices, refuse=10810)
    with pytest.raises(TelephonyError, match="403, code 10810"):
        exotel.set_agent_available("u1", True, "+919800000001")
    exotel._http, _ = _fake_users_api(devices, refuse=10810, refuse_in_200=True)  # failure inside an HTTP 200
    with pytest.raises(TelephonyError, match="403, code 10810"):
        exotel.set_agent_available("u1", True, "+919800000001")


def test_exotel_calls_ask_for_json_status_callbacks():
    import httpx

    placed = []

    def handler(request):
        placed.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"Call": {"Sid": f"sid{len(placed)}"}})

    exotel = _exotel()
    exotel._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert exotel.connect_call(AGENT_PHONE, PATIENT_PHONE, "https://api/cb") == "sid1"
    assert exotel.start_reminder_call(PATIENT_PHONE, "https://api/cb") == "sid2"
    # Exotel's default is multipart, which the webhook doesn't read.
    assert [p["StatusCallbackContentType"] for p in placed] == ["application/json"] * 2


def test_exotel_status_callbacks_and_popup_events_are_understood():
    exotel = _exotel()
    [done] = exotel.parse("completed", {"CallSid": "abc", "EventType": "terminal", "Status": "busy",
                                        "ConversationDuration": 0, "Legs": [{"Status": "busy"}]})
    assert (done.status, done.duration_seconds) == ("busy", 0)

    popup = {"CallSid": "abc", "From": "09876543210", "DialWhomNumber": "09800000002"}
    assert exotel.parse("agent", {**popup, "EventType": "Ringing", "Status": "busy"}) == []
    [dialled] = exotel.parse("agent", {**popup, "EventType": "Dial", "Status": "busy"})
    [answered] = exotel.parse("agent", {**popup, "EventType": "Answered", "Status": "busy"})
    [ended] = exotel.parse("agent", {**popup, "EventType": "Terminal", "Status": "free"})
    assert (dialled.kind, dialled.at) == ("agent_dialled", timeutil.now().timestamp())
    assert (answered.kind, answered.agent_phone, answered.from_phone) == ("answered", "09800000002", "09876543210")
    assert ended.kind == "agent_ended" and ended.event_key != answered.event_key

    # The same agent rung twice in one call: two legs, two keys. A provider retry repeats the key.
    first = exotel.parse("agent", {**popup, "EventType": "Terminal", "CurrentTime": "2026-12-07 10:00:05"})[0]
    again = exotel.parse("agent", {**popup, "EventType": "Terminal", "CurrentTime": "2026-12-07 10:00:05"})[0]
    second = exotel.parse("agent", {**popup, "EventType": "Terminal", "CurrentTime": "2026-12-07 10:01:10"})[0]
    assert first.event_key == again.event_key != second.event_key


def test_multipart_status_callbacks_are_refused_loudly(client, caplog):
    response = client.post("/webhooks/telephony/completed", params={"token": TOKEN},
                           files={"CallSid": (None, "abc"), "Status": (None, "completed")})
    assert response.status_code == 415
    assert any("multipart" in r.getMessage() for r in caplog.records)


ARJUN_PHONE = "+919800000003"


def _two_agents_available(client):
    book_online(client)
    aarti, arjun = staff_id("agent@mmpms.local"), staff_id("agent2@mmpms.local")
    for agent in (aarti, arjun):
        presence.connected(agent)
        presence.set_status(agent, "available")
    return aarti, arjun


def _leg(client, call_id, n, kind, phone, at):
    call_event(client, "agent", id=f"{call_id}-{n}", call_id=call_id, kind=kind, agent_phone=phone, at=at)


def test_only_a_full_unanswered_ring_counts_as_a_missed_call(client):
    aarti, arjun = _two_agents_available(client)
    t = 1_000_000.0
    call_event(client, "incoming", call_id="c30", **{"from": PATIENT_PHONE, "ivr": "1"})
    _leg(client, "c30", 1, "agent_dialled", ARJUN_PHONE, t)
    _leg(client, "c30", 2, "agent_ended", ARJUN_PHONE, t + 8)  # the caller hung up after 8 seconds
    assert presence.get_status(arjun) == "available"

    call_event(client, "incoming", call_id="c31", **{"from": PATIENT_PHONE, "ivr": "1"})
    _leg(client, "c31", 1, "agent_dialled", ARJUN_PHONE, t + 100)
    _leg(client, "c31", 2, "agent_ended", ARJUN_PHONE, t + 120)  # rang the full 20 seconds, unanswered
    assert presence.get_status(arjun) == "away"

    # No Dial seen for the leg (lost or not yet handled): no evidence, so no miss.
    presence.set_status(arjun, "available")
    _leg(client, "c31", 3, "agent_ended", ARJUN_PHONE, t + 140)
    assert presence.get_status(arjun) == "available"


def test_a_colleague_answering_first_is_not_a_miss_whatever_order_events_are_handled(client):
    aarti, arjun = _two_agents_available(client)
    t = 1_000_000.0
    call_event(client, "incoming", call_id="c32", **{"from": PATIENT_PHONE, "ivr": "1"})
    _leg(client, "c32", 1, "agent_dialled", AGENT_PHONE, t)
    _leg(client, "c32", 2, "agent_dialled", ARJUN_PHONE, t)
    # Aarti answers after 4 seconds; Arjun's ringing stops then. His Terminal is handled first.
    _leg(client, "c32", 3, "agent_ended", ARJUN_PHONE, t + 4)
    _leg(client, "c32", 4, "answered", AGENT_PHONE, t + 4)
    assert (presence.get_status(aarti), presence.get_status(arjun)) == ("busy", "available")
    _leg(client, "c32", 5, "agent_ended", AGENT_PHONE, t + 95)  # Aarti's leg ends: wrap-up
    assert presence.get_status(aarti) == "wrap_up"


def test_without_answered_events_the_agent_who_talked_is_not_set_away(client):
    aarti, _ = _two_agents_available(client)
    t = 1_000_000.0
    call_event(client, "incoming", call_id="c33", **{"from": PATIENT_PHONE, "ivr": "1"})
    _leg(client, "c33", 1, "agent_dialled", AGENT_PHONE, t)
    _leg(client, "c33", 2, "agent_ended", AGENT_PHONE, t + 185)  # far longer than a ring: she talked
    assert presence.get_status(aarti) == "available"
    # The Passthru after the Connect applet names who talked: she goes into wrap-up, and the call is hers.
    call_event(client, "completed", call_id="c33", status="completed", duration=185, agent_phone=AGENT_PHONE)
    assert presence.get_status(aarti) == "wrap_up"
    with session_scope() as session:
        call = session.scalars(select(Call).where(Call.provider_call_id == "c33")).one()
        assert call.agent_staff_id == aarti and call.answered_at is not None


def test_a_retried_older_availability_message_doesnt_switch_an_agent_back_on(client):
    from mmpms.worker.handlers import dispatch

    agent = staff_id("agent@mmpms.local")
    presence.connected(agent)
    presence.set_status(agent, "available")
    presence.set_status(agent, "away")
    drain_queue()
    assert get_telephony().availability == {"agent-agent": False}  # type: ignore[attr-defined]
    dispatch({"type": "agent_availability", "staff_id": str(agent), "available": True})  # redelivered late
    assert get_telephony().availability == {"agent-agent": False}  # type: ignore[attr-defined]


def test_one_agents_exotel_updates_never_overlap(client):
    from mmpms.worker.handlers import dispatch

    agent = staff_id("agent@mmpms.local")
    presence.connected(agent)
    presence.set_status(agent, "available")
    get_queue().receive(max_messages=10)  # handled by hand below
    held = presence.valkey().lock(f"presence:exotel-lock:{agent}", timeout=10)
    assert held.acquire(blocking=False)  # another worker is mid-update for this agent
    worker = threading.Thread(target=dispatch, args=({"type": "agent_availability", "staff_id": str(agent)},))
    worker.start()
    worker.join(timeout=0.5)
    assert worker.is_alive() and get_telephony().availability == {}  # type: ignore[attr-defined]
    held.release()
    worker.join(timeout=10)
    assert get_telephony().availability == {"agent-agent": True}  # type: ignore[attr-defined]


def test_changing_an_agents_phone_or_exotel_user_updates_exotel_at_once(client):
    agent = staff_id("agent@mmpms.local")
    presence.connected(agent)
    presence.set_status(agent, "available")
    drain_queue()
    exotel = get_telephony()
    exotel.availability.clear()  # type: ignore[attr-defined]
    admin = staff_headers(client, "ADMIN")

    # A change that fails (unknown department) is rolled back and tells Exotel nothing.
    refused = client.post(f"/api/admin/staff/{agent}", headers=admin,
                          json={"phone": "+919811100000", "department_id": str(presence.uuid.uuid4())})
    assert refused.status_code == 400 and get_queue().receive(max_messages=10) == []

    assert client.post(f"/api/admin/staff/{agent}", headers=admin, json={"phone": "+919811100000"}).status_code == 200
    drain_queue()
    assert exotel.availability == {"agent-agent": True}  # type: ignore[attr-defined]
    assert client.post(f"/api/admin/staff/{agent}", headers=admin,
                       json={"telephony_agent_id": "exo-new"}).status_code == 200
    drain_queue()
    assert exotel.availability == {"agent-agent": False, "exo-new": True}  # type: ignore[attr-defined]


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


def test_a_shared_phone_call_recording_needs_break_glass_for_a_restricted_patient_on_it(client):
    book_online(client, at=slot(10))  # Ravi, General Medicine
    book_online(client, name="Anu Kumar", dob="2016-06-01", booking_for="child", doctor="Dr. Sameer Joshi",
                at=slot(11))  # Anu, Psychiatry, on the same phone
    call = inbound_call(client)
    assert call.patient_id is None  # two patients on the phone: the call isn't linked to either
    supervisor = staff_headers(client, "SUPERVISOR")
    denied = client.post(f"/api/calls/{call.id}/recording", headers=supervisor)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "restricted_record"

    anu = next(p for p in client.get("/api/patients", params={"q": "Anu"}, headers=supervisor).json())
    grant = client.post(f"/api/patients/{anu['id']}/break-glass", headers=supervisor,
                        json={"reason_code": "patient_on_line", "reason_text": "Mother asked about the call"})
    assert grant.status_code == 201, grant.text
    assert client.post(f"/api/calls/{call.id}/recording", headers=supervisor).status_code == 200
    with session_scope() as session:
        played = session.scalars(select(AuditLog).where(AuditLog.action == "recording.played")).all()
        by_patient = {str(e.patient_id): e.grant_id for e in played}
        assert len(by_patient) == 2  # in both patients' audit trails
        assert str(by_patient[anu["id"]]) == grant.json()["id"]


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
    opened = client.get(f"/api/patients/{patient['id']}", headers=psychiatrist)
    assert opened.status_code == 200
    assert opened.json()["access_seconds_left"] is None  # no grant, so no time limit to show


def test_break_glass_needs_a_fresh_sign_in_and_expires(client):
    patient, headers = _sensitive_patient(client)
    timeutil.clock.advance(timedelta(minutes=10))  # signed in 10 minutes ago: too old
    reason = {"reason_code": "patient_on_line", "reason_text": "Patient asking about tomorrow's visit"}
    stale = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers, json=reason)
    assert stale.status_code == 403 and stale.json()["error"]["code"] == "reauth_required"

    headers = staff_headers(client, "AGENT")  # sign in again
    granted = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers, json=reason)
    assert granted.status_code == 201, granted.text
    opened = client.get(f"/api/patients/{patient['id']}", headers=headers)
    assert opened.status_code == 200
    # The record says how long the access has left, so the screen can warn before it runs out.
    assert opened.json()["access_seconds_left"] == 30 * 60
    timeutil.clock.advance(timedelta(minutes=12))
    reopened = client.get(f"/api/patients/{patient['id']}", headers=headers)
    assert reopened.json()["access_seconds_left"] == 18 * 60
    with session_scope() as session:
        views = session.scalars(select(AuditLog).where(AuditLog.action == "patient.viewed")).all()
        assert [str(v.grant_id) for v in views] == [granted.json()["id"]] * 2  # both views carry the grant

    timeutil.clock.advance(timedelta(minutes=31))
    headers = staff_headers(client, "AGENT")
    assert client.get(f"/api/patients/{patient['id']}", headers=headers).status_code == 403


def test_the_audit_log_shows_who_and_which_views_were_under_break_glass(client):
    patient, headers = _sensitive_patient(client)
    grant = client.post(f"/api/patients/{patient['id']}/break-glass", headers=headers,
                        json={"reason_code": "patient_on_line", "reason_text": "Patient asking about tomorrow's visit"})
    assert client.get(f"/api/patients/{patient['id']}", headers=headers).status_code == 200
    auditor = staff_headers(client, "AUDITOR")
    entries = client.get("/api/audit", params={"action": "patient.viewed"}, headers=auditor).json()
    assert [(e["grant_id"], e["actor_name"]) for e in entries] == [(grant.json()["id"], "Aarti Agent")]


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


def _wait_for_the_event_listener() -> None:
    """The app subscribes to Valkey in the background as it starts; an event published before that
    is lost, so a test that needs one delivered waits for the subscription first."""
    from mmpms.api.routers.realtime import hub

    deadline = time.monotonic() + 5
    while not hub.listening:
        assert time.monotonic() < deadline, "the app never subscribed to the agent events"
        time.sleep(0.02)


def _messages_until(ws, stop, seconds: float = 8) -> list[dict]:
    """What the agent socket receives until `stop(message)` is true or the server closes it (a close
    comes back as {"closed": code, "reason": reason}). The agent's own "away" from connecting may come
    first, depending on when it reaches the app. Reads in a thread, so a silent socket fails the test
    after `seconds` instead of hanging it."""
    received: list[dict] = []

    def read() -> None:
        while True:
            try:
                message = ws.receive_json()
            except WebSocketDisconnect as closed:
                received.append({"closed": closed.code, "reason": closed.reason})
                return
            received.append(message)
            if stop(message):
                return

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(timeout=seconds)
    return list(received)


def test_agent_websocket_signs_in_and_receives_presence_changes():
    with TestClient(create_app()) as client:
        _wait_for_the_event_listener()
        token = staff_headers(client, "AGENT")["Authorization"].split()[1]
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_json({"type": "auth", "token": token})
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["status"] == "away"
            ws.send_json({"type": "status", "status": "available"})
            received = _messages_until(ws, lambda m: m.get("status") == "available")
            assert received and received[-1] == {"type": "presence", "staff_id": received[-1]["staff_id"],
                                                 "status": "available"}
            assert [m["status"] for m in received[:-1]] in ([], ["away"])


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
            _wait_for_the_event_listener()
            token = staff_headers(client, "AGENT")["Authorization"].split()[1]
            with client.websocket_connect("/ws/agent") as ws:
                ws.send_json({"type": "auth", "token": token})
                assert ws.receive_json()["type"] == "hello"
                with session_scope() as session:
                    agent = session.scalars(select(StaffUser).where(StaffUser.email == "agent@mmpms.local")).one()
                    agent.is_active = False
                received = _messages_until(ws, lambda m: False)
                assert received and received[-1] == {"closed": 4401, "reason": "account disabled"}
                assert [m["status"] for m in received[:-1]] in ([], ["away"])  # only its own status first
    finally:
        get_settings().ws_recheck_seconds = 30


def test_each_valkey_database_has_its_own_events_channel(monkeypatch):
    # Pub/sub is shared by every database on a Valkey server, so the tests (db 1) and a local dev
    # server (db 0) would otherwise receive each other's events.
    from mmpms.config import get_settings

    settings = get_settings()
    server = settings.valkey_url.rsplit("/", 1)[0]
    monkeypatch.setattr(settings, "valkey_url", f"{server}/3")
    assert presence.channel() == "agent-events:3"
    monkeypatch.setattr(settings, "valkey_url", server)
    assert presence.channel() == "agent-events:0"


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
    pubsub.subscribe(presence.channel())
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
