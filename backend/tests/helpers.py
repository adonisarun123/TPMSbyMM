import re
from datetime import datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from mmpms.db import session_scope
from mmpms.models import Doctor
from mmpms.providers import get_sms
from tests.conftest import IST

TUESDAY = "2026-12-08"


def doctor_id(name: str) -> str:
    with session_scope() as session:
        doctor = session.scalars(select(Doctor).where(Doctor.full_name == name)).one()
        return str(doctor.id)


def last_otp_code() -> str:
    text = get_sms().sent[-1].payload["text"]  # type: ignore[attr-defined]
    match = re.match(r"(\d{6})", text)
    assert match, text
    return match.group(1)


def verify_phone(client: TestClient, phone: str) -> dict[str, str]:
    challenge = client.post("/public/otp", json={"phone": phone})
    assert challenge.status_code == 200, challenge.text
    verified = client.post("/public/otp/verify",
                           json={"challenge_id": challenge.json()["challenge_id"], "code": last_otp_code()})
    assert verified.status_code == 200, verified.text
    return {"Authorization": f"Bearer {verified.json()['token']}"}


def slot(hour: int, minute: int = 0, day: str = TUESDAY) -> str:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hour, minute, tzinfo=IST).isoformat()


def book_online(client: TestClient, *, phone: str = "+919876543210", name: str = "Ravi Kumar",
                dob: str = "1985-04-12", doctor: str = "Dr. Asha Rao", at: str | None = None,
                whatsapp: bool = True, sms: bool = True, voice: bool = False, language: str = "en",
                booking_for: str = "self", follow_up: bool = False) -> dict[str, Any]:
    headers = verify_phone(client, phone)
    response = client.post("/public/appointments", headers=headers, json={
        "doctor_id": doctor_id(doctor),
        "starts_at": at or slot(10),
        "patient": {"full_name": name, "date_of_birth": dob, "sex": "male", "preferred_language": language},
        "booking_for": booking_for,
        "consent": {"whatsapp": whatsapp, "sms": sms, "voice": voice, "follow_up": follow_up},
        "notice_version": "2026-12-v1",
    })
    return {"response": response, "headers": headers}
