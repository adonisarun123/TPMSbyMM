"""Reference data for development and tests: one branch, departments, doctors, staff and templates.

Run with:  python -m mmpms.seed
Safe to run more than once. Real deployments load their own departments, doctors and staff;
the message templates must match what was approved by Meta and registered on DLT.
"""

from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms.db import session_scope
from mmpms.models import Branch, Department, Doctor, DoctorSchedule, MessageTemplate, StaffUser

DEPARTMENTS = [
    # name, public name, sensitive
    ("General Medicine", "General Medicine", False),
    ("Paediatrics", "Paediatrics", False),
    ("Orthopaedics", "Orthopaedics", False),
    ("Dermatology", "Dermatology", False),
    ("Psychiatry", "Wellness Clinic", True),
]

DOCTORS = [
    ("Dr. Asha Rao", "General Medicine"),
    ("Dr. Vikram Mehta", "General Medicine"),
    ("Dr. Neha Kapoor", "Paediatrics"),
    ("Dr. Arjun Singh", "Orthopaedics"),
    ("Dr. Priya Nair", "Dermatology"),
    ("Dr. Sameer Joshi", "Psychiatry"),
]

STAFF = [
    ("admin@mmpms.local", "Anita Admin", "ADMIN"),
    ("supervisor@mmpms.local", "Suresh Supervisor", "SUPERVISOR"),
    ("agent@mmpms.local", "Aarti Agent", "AGENT"),
    ("desk@mmpms.local", "Deepak Desk", "FRONT_DESK"),
    ("doctor@mmpms.local", "Dr. Asha Rao", "DOCTOR"),
    ("auditor@mmpms.local", "Ishaan Auditor", "AUDITOR"),
]


def _vars(*specs: tuple[str, str, int]) -> list[dict[str, Any]]:
    return [{"name": n, "type": t, "max_len": m} for n, t, m in specs]


APPOINTMENT_VARS = _vars(("patient_first_name", "text", 30), ("hospital_name", "text", 40),
                         ("department", "text", 40), ("date", "date", 24), ("time", "time", 10))
SMS_VARS = _vars(("patient_first_name", "text", 30), ("hospital_name", "text", 40), ("date", "date", 24),
                 ("time", "time", 10), ("hospital_phone", "phone", 16))
OTP_VARS = _vars(("code", "text", 6), ("hospital_name", "text", 40), ("minutes", "text", 3))
REMINDER_BUTTONS = {
    "en": [{"text": "Confirm", "payload": "confirm"}, {"text": "Reschedule", "payload": "reschedule"}],
    "hi": [{"text": "पुष्टि करें", "payload": "confirm"}, {"text": "समय बदलें", "payload": "reschedule"}],
}

# (key, channel, language, provider template ID, body, variables, buttons)
# DLT IDs below are placeholders: replace them with the IDs issued when the templates are registered.
TEMPLATES: list[tuple[str, str, str, str, str, list[dict[str, Any]], list[dict[str, Any]]]] = [
    ("booking_confirmation", "whatsapp", "en", "booking_confirmation_v1",
     "Hello {patient_first_name}, your appointment at {hospital_name} ({department}) is booked for {date} at "
     "{time}. We will remind you before your visit.", APPOINTMENT_VARS, []),
    ("booking_confirmation", "whatsapp", "hi", "booking_confirmation_v1",
     "नमस्ते {patient_first_name}, {hospital_name} ({department}) में आपकी अपॉइंटमेंट {date} को {time} बजे के लिए "
     "बुक हो गई है। हम आपकी विज़िट से पहले आपको याद दिलाएँगे।", APPOINTMENT_VARS, []),
    ("appointment_reminder", "whatsapp", "en", "appointment_reminder_v1",
     "Reminder: {patient_first_name}, you have an appointment at {hospital_name} ({department}) on {date} at "
     "{time}. Please confirm, or ask us to find a new time.", APPOINTMENT_VARS, REMINDER_BUTTONS["en"]),
    ("appointment_reminder", "whatsapp", "hi", "appointment_reminder_v1",
     "याद दिलाना: {patient_first_name}, {hospital_name} ({department}) में आपकी अपॉइंटमेंट {date} को {time} बजे "
     "है। कृपया पुष्टि करें या नया समय माँगें।", APPOINTMENT_VARS, REMINDER_BUTTONS["hi"]),
    ("booking_confirmation", "sms", "en", "DLT-PLACEHOLDER-BOOKED-EN",
     "Dear {patient_first_name}, your appointment at {hospital_name} is booked for {date} at {time}. "
     "To change it call {hospital_phone}.", SMS_VARS, []),
    ("booking_confirmation", "sms", "hi", "DLT-PLACEHOLDER-BOOKED-HI",
     "प्रिय {patient_first_name}, {hospital_name} में आपकी अपॉइंटमेंट {date} को {time} बजे बुक है। बदलने के लिए "
     "{hospital_phone} पर कॉल करें।", SMS_VARS, []),
    ("appointment_reminder", "sms", "en", "DLT-PLACEHOLDER-REMIND-EN",
     "Reminder: Dear {patient_first_name}, your appointment at {hospital_name} is on {date} at {time}. "
     "To reschedule call {hospital_phone}.", SMS_VARS, []),
    ("appointment_reminder", "sms", "hi", "DLT-PLACEHOLDER-REMIND-HI",
     "याद दिलाना: प्रिय {patient_first_name}, {hospital_name} में आपकी अपॉइंटमेंट {date} को {time} बजे है। समय "
     "बदलने के लिए {hospital_phone} पर कॉल करें।", SMS_VARS, []),
    ("otp", "sms", "en", "DLT-PLACEHOLDER-OTP-EN",
     "{code} is your {hospital_name} verification code. It expires in {minutes} minutes. Do not share it.",
     OTP_VARS, []),
    ("otp", "sms", "hi", "DLT-PLACEHOLDER-OTP-HI",
     "{code} आपका {hospital_name} सत्यापन कोड है। यह {minutes} मिनट में समाप्त हो जाएगा। इसे किसी को न बताएँ।",
     OTP_VARS, []),
]


def run(session: Session) -> None:
    branch = session.scalars(select(Branch).where(Branch.code == "MAIN")).first()
    if branch is None:
        branch = Branch(code="MAIN", name="Main Hospital")
        session.add(branch)
        session.flush()

    departments: dict[str, Department] = {}
    for name, public_name, sensitive in DEPARTMENTS:
        dept = session.scalars(select(Department).where(Department.branch_id == branch.id,
                                                        Department.name == name)).first()
        if dept is None:
            dept = Department(branch_id=branch.id, name=name, public_name=public_name, is_sensitive=sensitive,
                              is_bookable_online=True)
            session.add(dept)
            session.flush()
        departments[name] = dept

    for full_name, dept_name in DOCTORS:
        doctor = session.scalars(select(Doctor).where(Doctor.full_name == full_name)).first()
        if doctor is None:
            doctor = Doctor(branch_id=branch.id, department_id=departments[dept_name].id, full_name=full_name,
                            is_active=True)
            session.add(doctor)
            session.flush()
            for weekday in range(6):  # Monday to Saturday mornings, weekday evenings
                session.add(DoctorSchedule(doctor_id=doctor.id, weekday=weekday, start_time=time(9, 30),
                                           end_time=time(13, 30), slot_minutes=15))
                if weekday < 5:
                    session.add(DoctorSchedule(doctor_id=doctor.id, weekday=weekday, start_time=time(16, 0),
                                               end_time=time(18, 0), slot_minutes=15))

    for email, full_name, role in STAFF:
        if session.scalars(select(StaffUser).where(StaffUser.email == email)).first() is None:
            session.add(StaffUser(email=email, full_name=full_name, role=role, branch_id=branch.id,
                                  external_sub=f"dev-{role.lower()}", is_active=True))

    for key, channel, language, provider_id, body, variables, buttons in TEMPLATES:
        existing = session.scalars(select(MessageTemplate).where(
            MessageTemplate.key == key, MessageTemplate.channel == channel, MessageTemplate.language == language
        )).first()
        if existing is None:
            session.add(MessageTemplate(key=key, channel=channel, language=language, provider_template_id=provider_id,
                                        body=body, variables=variables, buttons=buttons, is_active=True))
    session.flush()


def main() -> None:
    with session_scope() as session:
        run(session)
    print("Seed data is in place.")


if __name__ == "__main__":
    main()
