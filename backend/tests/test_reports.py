from datetime import timedelta

from mmpms import timeutil
from mmpms.db import session_scope
from mmpms.models import CallTask, Patient
from tests.conftest import drain_queue, staff_headers, tick
from tests.helpers import book_online

TOKEN = "dev-telephony-webhook-token"


def _call(client, stage, call_id, **event):
    event = {"id": f"{stage}-{call_id}", "kind": stage, "call_id": call_id, **event}
    response = client.post(f"/webhooks/telephony/{stage}", params={"token": TOKEN}, json={"events": [event]})
    assert response.status_code == 200, response.text
    drain_queue()


def _answered_after(client, call_id, seconds):
    _call(client, "incoming", call_id, **{"from": "+919876543210"})
    timeutil.clock.advance(timedelta(seconds=seconds))
    _call(client, "answered", call_id, agent_phone="+919800000002")
    _call(client, "completed", call_id, status="completed", duration=60)


def test_report_counts_calls_against_the_answer_target(client):
    book_online(client)
    tick()  # sends the booking confirmation
    _answered_after(client, "c1", 20)  # on target
    _answered_after(client, "c2", 45)  # answered, but slower than 30 seconds
    _call(client, "incoming", "c3", **{"from": "+919811111111"})
    _call(client, "completed", "c3", status="no_answer")  # the caller gave up
    _call(client, "incoming", "c4", **{"from": "+919822222222"})  # still ringing: not counted either way
    with session_scope() as session:
        patient_id = session.query(Patient.id).scalar()
        task = CallTask(patient_id=patient_id, reason="outbound_unanswered", created_at=timeutil.now())
        session.add(task)
        session.flush()
        task.status, task.closed_at = "done", timeutil.now() + timedelta(hours=2)

    report = client.get("/api/reports", params={"from": "2026-12-07", "to": "2026-12-08"},
                        headers=staff_headers(client, "SUPERVISOR")).json()
    calls = report["calls"]
    assert (calls["offered"], calls["answered"], calls["abandoned"]) == (4, 2, 1)
    assert calls["answer_rate"] == 0.6667 and calls["abandon_rate"] == 0.3333
    assert calls["answered_within_target"] == 1 and calls["service_level"] == 0.3333
    assert calls["average_wait_seconds"] == 32.5 and calls["target_rate"] == 0.8
    assert report["callbacks"]["closed_within_target"] == 1 and report["callbacks"]["median_hours_to_close"] == 2.0
    confirmation = next(m for m in report["messages"] if m["template"] == "booking_confirmation")
    assert confirmation["channel"] == "whatsapp" and confirmation["sent"] == 1
    assert report["appointments"]["by_source"] == {"web": 1}
    assert [d["inbound"] for d in report["daily"]] == [4, 0]
    assert "Ravi" not in str(report) and "9876543210" not in str(report)  # counts only


def test_reports_are_for_supervisors_and_admins_only(client):
    assert client.get("/api/reports", headers=staff_headers(client, "ADMIN")).status_code == 200
    for role in ("AGENT", "FRONT_DESK", "DOCTOR", "AUDITOR"):
        assert client.get("/api/reports", headers=staff_headers(client, role)).status_code == 403
    too_long = client.get("/api/reports", params={"from": "2026-01-01", "to": "2026-12-07"},
                          headers=staff_headers(client, "ADMIN"))
    assert too_long.status_code == 400
