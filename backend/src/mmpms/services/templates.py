"""Message templates with a typed allowlist of variables.

Only variables named in a template's allowlist can be sent, each checked against its type and
length. Patient-facing text uses a department's public name, so sensitive departments are never
named in a message.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.errors import NotFound
from mmpms.models import Appointment, Department, MessageTemplate, Patient

ALLOWED_TYPES = {"text", "date", "time", "phone"}
_WHITESPACE = re.compile(r"\s+")

HINDI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर",
                "नवंबर", "दिसंबर"]


@dataclass(frozen=True)
class Rendered:
    template: MessageTemplate
    values: dict[str, str]
    ordered: list[str]  # in the template's variable order, as providers expect
    text: str  # filled body, used for SMS and previews


def find_template(session: Session, key: str, channel: str, language: str) -> MessageTemplate:
    rows = session.scalars(
        select(MessageTemplate).where(
            MessageTemplate.key == key, MessageTemplate.channel == channel, MessageTemplate.is_active.is_(True)
        )
    ).all()
    by_lang = {t.language: t for t in rows}
    template = by_lang.get(language) or by_lang.get("en")
    if template is None:
        raise NotFound(f"no active {channel} template '{key}'")
    return template


def _clean(value: str, max_len: int) -> str:
    # WhatsApp rejects new lines, tabs and long runs of spaces in variables.
    return _WHITESPACE.sub(" ", value).strip()[:max_len]


def render(template: MessageTemplate, source: dict[str, Any]) -> Rendered:
    values: dict[str, str] = {}
    for spec in template.variables:
        name, kind, max_len = spec["name"], spec.get("type", "text"), int(spec.get("max_len", 40))
        if kind not in ALLOWED_TYPES:
            raise ValueError(f"template {template.key} has unknown variable type {kind}")
        if name not in source:
            raise ValueError(f"template {template.key} needs '{name}'")
        values[name] = _clean(str(source[name]), max_len)
    text = template.body
    for name, value in values.items():
        text = text.replace("{" + name + "}", value)
    return Rendered(template, values, [values[spec["name"]] for spec in template.variables], text)


def format_date(value: datetime, language: str) -> str:
    local = timeutil.to_local(value)
    if language == "hi":
        return f"{local.day} {HINDI_MONTHS[local.month - 1]}"
    return local.strftime("%a %d %b").replace(" 0", " ")


def format_time(value: datetime) -> str:
    return timeutil.to_local(value).strftime("%I:%M %p").lstrip("0")


def appointment_values(session: Session, appointment: Appointment, language: str) -> dict[str, str]:
    """The only appointment facts any template can use."""
    patient = session.get(Patient, appointment.patient_id)
    department = session.get(Department, appointment.department_id)
    assert patient is not None and department is not None
    settings = get_settings()
    return {
        "patient_first_name": patient.full_name.split()[0] if patient.full_name else "",
        "hospital_name": settings.hospital_name,
        "department": department.public_name,
        "date": format_date(appointment.starts_at, language),
        "time": format_time(appointment.starts_at),
        "hospital_phone": settings.hospital_phone,
    }
