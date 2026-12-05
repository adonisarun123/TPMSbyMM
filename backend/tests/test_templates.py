import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from mmpms.db import session_scope
from mmpms.models import AuditLog, MessageTemplate
from mmpms.providers import get_whatsapp
from tests.conftest import staff_headers, tick
from tests.helpers import book_online, slot

NEW_WORDING = ("Hello {patient_first_name}, you are booked at {hospital_name} ({department}) on {date} at {time}. "
               "Please arrive 15 minutes early.")


def _draft(client, admin, **overrides):
    body = {"key": "booking_confirmation", "channel": "whatsapp", "language": "en", "body": NEW_WORDING,
            "send_roles": ["FRONT_DESK"], **overrides}
    return client.post("/api/message-templates", headers=admin, json=body)


def _sent_templates():
    return [r.payload["template"] for r in get_whatsapp().sent if r.kind == "template"]  # type: ignore[attr-defined]


def test_maker_drafts_checker_approves_and_it_is_used_only_once_turned_on(client):
    admin, auditor = staff_headers(client, "ADMIN"), staff_headers(client, "AUDITOR")
    drafted = _draft(client, admin)
    assert drafted.status_code == 201, drafted.text
    version = drafted.json()
    assert (version["version"], version["status"], version["is_system"]) == (2, "draft", True)
    assert version["provider_text"].startswith("Hello {{1}}, you are booked at {{2}} ({{3}}) on {{4}} at {{5}}.")
    assert [v["name"] for v in version["variables"]] == ["patient_first_name", "hospital_name", "department", "date",
                                                         "time"]
    assert version["purpose"] == "appointment_reminders"  # fixed for the system's own templates
    template_id = version["id"]

    assert client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                       json={"approve": True, "checked_for_health_information": True}).status_code == 409  # not sent
    assert client.post(f"/api/message-templates/{template_id}/submit", headers=admin).json()["status"] == "in_review"
    assert client.put(f"/api/message-templates/{template_id}", headers=admin,
                      json={"body": NEW_WORDING + " Thanks."}).status_code == 409  # fixed once in review
    assert client.post(f"/api/message-templates/{template_id}/review", headers=admin,
                       json={"approve": True, "checked_for_health_information": True}).status_code == 403
    assert client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                       json={"approve": True}).status_code == 400  # must confirm the health-information check
    approved = client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                           json={"approve": True, "checked_for_health_information": True}).json()
    assert approved["status"] == "approved" and approved["reviewed_by"] == "Ishaan Auditor"

    # Approved but not yet approved by Meta: bookings still use version 1.
    book_online(client)
    tick()
    assert _sent_templates()[-1] == "booking_confirmation_v1"

    assert client.post(f"/api/message-templates/{template_id}/activate", headers=admin,
                       json={"provider_template_id": "Booking Confirmation"}).status_code == 400
    active = client.post(f"/api/message-templates/{template_id}/activate", headers=admin,
                         json={"provider_template_id": "booking_confirmation_v2"}).json()
    assert active["status"] == "active"
    versions = {v["version"]: v["status"] for v in client.get("/api/message-templates", headers=auditor).json()
                if v["key"] == "booking_confirmation" and v["channel"] == "whatsapp" and v["language"] == "en"}
    assert versions == {1: "retired", 2: "active"}

    book_online(client, phone="+919811111111", name="Meena Shah", at=slot(11))
    tick()
    assert _sent_templates()[-1] == "booking_confirmation_v2"
    with session_scope() as session:
        actions = session.scalars(select(AuditLog.action).where(AuditLog.action.like("template.%"))).all()
    assert actions == ["template.drafted", "template.submitted", "template.approved", "template.activated"]


def test_the_same_wording_can_be_registered_again_under_a_new_provider_id(client):
    admin, auditor = staff_headers(client, "ADMIN"), staff_headers(client, "AUDITOR")
    same = _draft(client, admin, key="otp", channel="sms", send_roles=[],
                  body="{code} is your {hospital_name} verification code. It expires in {minutes} minutes. Do not "
                       "share it.")
    assert same.status_code == 201, same.text  # e.g. replacing the placeholder DLT ID with the issued one
    template_id = same.json()["id"]
    client.post(f"/api/message-templates/{template_id}/submit", headers=admin)
    client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                json={"approve": True, "checked_for_health_information": True})
    assert client.post(f"/api/message-templates/{template_id}/activate", headers=admin,
                       json={"provider_template_id": "DLT-PLACEHOLDER-OTP-EN"}).status_code == 400  # digits only
    active = client.post(f"/api/message-templates/{template_id}/activate", headers=admin,
                         json={"provider_template_id": "1107161234567890123"}).json()
    assert active["status"] == "active" and active["category"] == "authentication"


def test_checker_sends_a_draft_back_with_a_note(client):
    admin, auditor = staff_headers(client, "ADMIN"), staff_headers(client, "AUDITOR")
    template_id = _draft(client, admin).json()["id"]
    client.post(f"/api/message-templates/{template_id}/submit", headers=admin)
    assert client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                       json={"approve": False}).status_code == 400  # a note is required
    returned = client.post(f"/api/message-templates/{template_id}/review", headers=auditor,
                           json={"approve": False, "note": "Say 'Please arrive early' without the 15 minutes."}).json()
    assert returned["status"] == "draft" and returned["review_note"].startswith("Say")
    edited = client.put(f"/api/message-templates/{template_id}", headers=admin,
                        json={"body": NEW_WORDING.replace(" 15 minutes", ""), "send_roles": ["FRONT_DESK"]})
    assert edited.status_code == 200 and "15 minutes" not in edited.json()["body"]
    assert client.post(f"/api/message-templates/{template_id}/submit", headers=admin).json()["status"] == "in_review"


def test_wording_is_fixed_in_the_database_once_submitted(client):
    admin = staff_headers(client, "ADMIN")
    template_id = _draft(client, admin).json()["id"]
    client.post(f"/api/message-templates/{template_id}/submit", headers=admin)
    with pytest.raises(DBAPIError, match="fixed once sent for review"), session_scope() as session:
        session.execute(text("UPDATE message_templates SET body = 'Changed behind the checker''s back, {time}.' "
                             "WHERE id = :id"), {"id": template_id})
    with pytest.raises(DBAPIError, match="only an approved version"), session_scope() as session:
        session.execute(text("UPDATE message_templates SET status = 'active', provider_template_id = 'x' "
                             "WHERE id = :id"), {"id": template_id})


@pytest.mark.parametrize(("overrides", "message"), [
    ({"body": "Hello {patient_first_name}, your result is ready at {hospital_name}."}, None),
    ({"body": "Hello {patient_name}, see you at {hospital_name}."}, "not a value the system can fill in"),
    ({"body": "{patient_first_name}, see you at {hospital_name}."}, "start or end with a value"),
    ({"body": "Hello {patient_first_name}, see you at the Psychiatry clinic."}, "sensitive department"),
    ({"body": "Hello {patient_first_name}, your lab result is ready."}, "must not name tests"),
    ({"body": "Hello {patient_first_name}, {patient_first_name} again."}, "used twice"),
    ({"key": "fasting_prep", "purpose": "appointment_reminders",
      "body": "Hello {patient_first_name}, you are {delay_minutes} late."}, "isn't available"),
    ({"key": "otp", "channel": "sms", "body": "Your code is {code} for {hospital_name}.",
      "send_roles": ["AGENT"]}, "only sent by the system"),
])
def test_drafts_are_checked(client, overrides, message):
    response = _draft(client, staff_headers(client, "ADMIN"), **overrides)
    if message is None:
        assert response.status_code == 201, response.text  # "result" alone is not flagged; the checker reads it
    else:
        assert response.status_code == 400 and message in response.json()["error"]["message"], response.text


def test_new_templates_need_a_purpose_and_one_draft_at_a_time(client):
    admin = staff_headers(client, "ADMIN")
    prep = {"key": "fasting_prep", "channel": "whatsapp", "language": "en", "send_roles": ["FRONT_DESK", "AGENT"],
            "body": "Hello {patient_first_name}, for your visit on {date} please do not eat for 10 hours before."}
    assert client.post("/api/message-templates", headers=admin, json=prep).status_code == 400  # no purpose
    created = client.post("/api/message-templates", headers=admin, json=prep | {"purpose": "appointment_reminders"})
    assert created.status_code == 201 and created.json()["version"] == 1
    again = client.post("/api/message-templates", headers=admin, json=prep | {"purpose": "appointment_reminders"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "draft_exists"
    assert client.post(f"/api/message-templates/{created.json()['id']}/discard", headers=admin).json()["status"] \
        == "discarded"
    assert client.post("/api/message-templates", headers=admin,
                       json=prep | {"purpose": "appointment_reminders"}).json()["version"] == 2


def test_system_templates_are_replaced_not_retired_and_roles_are_separate(client):
    admin, auditor = staff_headers(client, "ADMIN"), staff_headers(client, "AUDITOR")
    with session_scope() as session:
        system_id = session.scalars(select(MessageTemplate.id).where(
            MessageTemplate.key == "appointment_reminder", MessageTemplate.status == "active")).first()
    retired = client.post(f"/api/message-templates/{system_id}/retire", headers=admin)
    assert retired.status_code == 409 and retired.json()["error"]["code"] == "system_template"
    assert _draft(client, auditor).status_code == 403  # the checker never drafts
    for role in ("AGENT", "FRONT_DESK", "DOCTOR", "SUPERVISOR"):
        assert client.get("/api/message-templates", headers=staff_headers(client, role)).status_code == 403
    catalogue = client.get("/api/message-templates/catalogue", headers=admin).json()
    contexts = catalogue["contexts"]
    assert "delay_minutes" in contexts["delay"] and "delay_minutes" not in contexts["appointment"]
