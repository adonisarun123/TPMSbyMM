"""Message templates with a typed allowlist of variables.

Only variables named in a template's allowlist can be sent, each checked against its type and
length. Patient-facing text uses a department's public name, so sensitive departments are never
named in a message. A template's variables come from its wording: every {name} in the body must
be in VARIABLES, and only the ones its kind of message can supply.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.errors import BadRequest, NotFound
from mmpms.models import Appointment, Department, MessageTemplate, Patient

ALLOWED_TYPES = {"text", "date", "time", "phone"}
_WHITESPACE = re.compile(r"\s+")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")

# Every value any template can use: (type, max length, what it is). No free text: a value is
# always something the system fills in, never words a member of staff types.
VARIABLES: dict[str, tuple[str, int, str]] = {
    "patient_first_name": ("text", 30, "The patient's first name only (others may read a shared phone)"),
    "hospital_name": ("text", 40, "The hospital's name"),
    "hospital_phone": ("phone", 16, "The hospital's phone number"),
    "department": ("text", 40, "The department's public name; sensitive departments are never named"),
    "date": ("date", 24, "The appointment date"),
    "time": ("time", 10, "The appointment time"),
    "delay_minutes": ("text", 3, "How many minutes the doctor is running late"),
    "code": ("text", 6, "The one-time code"),
    "minutes": ("text", 3, "How many minutes the code works for"),
}
PATIENT_VARS = ("patient_first_name", "hospital_name", "hospital_phone")
APPOINTMENT_VARS = (*PATIENT_VARS, "department", "date", "time")
CONTEXTS: dict[str, tuple[str, ...]] = {
    "patient": PATIENT_VARS,
    "appointment": APPOINTMENT_VARS,
    "delay": (*APPOINTMENT_VARS, "delay_minutes"),
    "otp": ("code", "minutes", "hospital_name"),
}
# Templates the system sends itself: what each can draw on and the consent it needs. Their keys
# can't be retired, only replaced by a newer approved version.
SYSTEM_TEMPLATES: dict[str, tuple[str, str]] = {
    "booking_confirmation": ("appointment", "appointment_reminders"),
    "appointment_reminder": ("appointment", "appointment_reminders"),
    "doctor_delay": ("delay", "appointment_reminders"),
    "post_visit_followup": ("appointment", "follow_up_care"),
    "conversation_followup": ("patient", "service_updates"),
    "otp": ("otp", "authentication"),
}
# Sent only by the system, the inbox or the delay notice; never offered in the send drawer.
NOT_SENT_BY_HAND = frozenset({"doctor_delay", "conversation_followup", "otp"})
# Purposes a new template can be drafted for (each is a consent the patient gives separately).
DRAFT_PURPOSES = ("appointment_reminders", "follow_up_care")
SEND_ROLES = ("SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR")
MAX_BODY = {"whatsapp": 1024, "sms": 500}
# DLT allows at most 30 characters in each {#var#}; longer values are cut so the SMS is still
# accepted. Confirm the limit with your DLT operator.
SMS_VALUE_MAX = 30
# Outbound messages never name tests, results, diagnoses or treatments. This catches the obvious
# ones; the checker reads every draft for the rest. Each is matched at the start of a word.
CLINICAL_WORDS = ("diagnos", "test result", "lab result", "report is ready", "biopsy", "scan result", "hiv",
                  "cancer", "tumour", "tumor", "chemo", "pregnan", "psychiatr", "oncolog", "prescription",
                  "medication", "dialysis")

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
            MessageTemplate.key == key, MessageTemplate.channel == channel, MessageTemplate.status == "active"
        )
    ).all()
    by_lang = {t.language: t for t in rows}
    template = by_lang.get(language) or by_lang.get("en")
    if template is None:
        raise NotFound(f"no active {channel} template '{key}'")
    return template


def _clean(value: str, max_len: int) -> str:
    # WhatsApp rejects new lines, tabs and long runs of spaces in variables.
    return _WHITESPACE.sub(" ", value).strip()[:max_len].rstrip()


def render(template: MessageTemplate, source: dict[str, Any]) -> Rendered:
    values: dict[str, str] = {}
    for spec in template.variables:
        name, kind, max_len = spec["name"], spec.get("type", "text"), int(spec.get("max_len", 40))
        if template.channel == "sms":
            max_len = min(max_len, SMS_VALUE_MAX)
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


def format_time(value: datetime, language: str = "en") -> str:
    local = timeutil.to_local(value)
    if language == "hi":
        return f"{local.hour}:{local.minute:02d}"  # 24-hour, as Hindi notices write it ("14:30 बजे"), not "AM"/"PM"
    return local.strftime("%I:%M %p").lstrip("0")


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
        "time": format_time(appointment.starts_at, language),
        "hospital_phone": settings.hospital_phone,
    }


def patient_values(patient: Patient | None, language: str) -> dict[str, str]:
    settings = get_settings()
    first = patient.full_name.split()[0] if patient and patient.full_name else ("जी" if language == "hi" else "there")
    return {"patient_first_name": first, "hospital_name": settings.hospital_name,
            "hospital_phone": settings.hospital_phone}


def needs_appointment(variables: list[dict[str, Any]]) -> bool:
    return any(v["name"] in ("department", "date", "time", "delay_minutes") for v in variables)


# ------------------------------------------------------------------ checking a draft
def variables_for(body: str, allowed: tuple[str, ...]) -> list[dict[str, Any]]:
    """The typed variable list for a body, in the order the provider numbers them."""
    names = _PLACEHOLDER.findall(body)
    leftover = _PLACEHOLDER.sub("", body)
    if "{" in leftover or "}" in leftover:
        raise BadRequest("use {name} for a value, with a name from the list; no other braces")
    seen: list[str] = []
    for name in names:
        if name not in VARIABLES:
            raise BadRequest(f"{{{name}}} is not a value the system can fill in")
        if name not in allowed:
            raise BadRequest(f"{{{name}}} isn't available in this kind of message")
        if name in seen:
            raise BadRequest(f"{{{name}}} is used twice; use each value once")
        seen.append(name)
    return [{"name": n, "type": VARIABLES[n][0], "max_len": VARIABLES[n][1]} for n in seen]


def _mentions(text: str, word: str, *, whole: bool = False) -> bool:
    """Whether a word starts with `word` (or is exactly it): "hiv" is not in "Shivaji" or "archive"."""
    return re.search(r"\b" + re.escape(word) + (r"\b" if whole else ""), text) is not None


def check_body(session: Session, channel: str, body: str) -> None:
    text = body.strip()
    if len(text) < 10:
        raise BadRequest("the message is too short")
    if len(text) > MAX_BODY[channel]:
        raise BadRequest(f"a {channel} template can be at most {MAX_BODY[channel]} characters")
    if channel == "whatsapp" and (text.startswith("{") or text.endswith("}")):
        raise BadRequest("WhatsApp rejects templates that start or end with a value; add words around it")
    lower = text.lower()
    for name, public in session.execute(select(Department.name, Department.public_name)
                                        .where(Department.is_sensitive.is_(True))):
        if name.lower() != public.lower() and _mentions(lower, name.lower(), whole=True):
            raise BadRequest(f"the message names {name}, a sensitive department; use {{department}}, "
                             f"which sends its public name ({public})")
    for word in CLINICAL_WORDS:
        if _mentions(lower, word):
            raise BadRequest(f"the message mentions '{word}'; messages must not name tests, results, "
                             "diagnoses or treatments")


def provider_text(channel: str, body: str) -> str:
    """The wording as it is registered: {{1}}, {{2}} for WhatsApp; {#var#} for DLT."""
    if channel == "sms":
        return _PLACEHOLDER.sub("{#var#}", body)
    order: list[str] = []

    def number(match: re.Match[str]) -> str:
        if match.group(1) not in order:
            order.append(match.group(1))
        return "{{" + str(order.index(match.group(1)) + 1) + "}}"

    return _PLACEHOLDER.sub(number, body)
