"""Sample data for development and tests: one branch, departments, doctors, staff and templates.

Run with:  python -m mmpms.seed   (development only; it refuses to run elsewhere)
Safe to run more than once. A real environment is set up with mmpms.tools.bootstrap instead,
which adds the branch, the system templates and a first admin, and nothing made up.
"""

from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.db import session_scope
from mmpms.models import Branch, Department, Doctor, DoctorSchedule, MessageTemplate, StaffUser
from mmpms.services.templates import CONTEXTS, SYSTEM_TEMPLATES, variables_for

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
    # email, name, role, desk phone (rung first for click-to-call), department (doctors)
    ("admin@mmpms.local", "Anita Admin", "ADMIN", None, None),
    ("supervisor@mmpms.local", "Suresh Supervisor", "SUPERVISOR", "+919800000001", None),
    ("agent@mmpms.local", "Aarti Agent", "AGENT", "+919800000002", None),
    ("agent2@mmpms.local", "Arjun Agent", "AGENT", "+919800000003", None),
    ("desk@mmpms.local", "Deepak Desk", "FRONT_DESK", "+919800000004", None),
    ("doctor@mmpms.local", "Dr. Asha Rao", "DOCTOR", None, "General Medicine"),
    ("psychiatrist@mmpms.local", "Dr. Sameer Joshi", "DOCTOR", None, "Psychiatry"),
    ("auditor@mmpms.local", "Ishaan Auditor", "AUDITOR", None, None),
]


REMINDER_BUTTONS = {
    "en": [{"text": "Confirm", "payload": "confirm"}, {"text": "Reschedule", "payload": "reschedule"}],
    "hi": [{"text": "पुष्टि करें", "payload": "confirm"}, {"text": "समय बदलें", "payload": "reschedule"}],
}

# (key, channel, language, provider template ID, body, buttons). Each {value} becomes a typed
# variable, in order (see templates.VARIABLES). DLT IDs below are placeholders: in a real
# deployment templates are drafted, approved and turned on in the PMS (Message templates).
TEMPLATES: list[tuple[str, str, str, str, str, list[dict[str, Any]]]] = [
    ("booking_confirmation", "whatsapp", "en", "booking_confirmation_v1",
     "Hello {patient_first_name}, your appointment at {hospital_name} ({department}) is booked for {date} at "
     "{time}. We will remind you before your visit.", []),
    ("booking_confirmation", "whatsapp", "hi", "booking_confirmation_v1",
     "नमस्ते {patient_first_name}, {hospital_name} ({department}) में आपकी अपॉइंटमेंट {date} को {time} बजे के लिए "
     "बुक हो गई है। हम आपकी विज़िट से पहले आपको याद दिलाएँगे।", []),
    ("appointment_reminder", "whatsapp", "en", "appointment_reminder_v1",
     "Reminder: {patient_first_name}, you have an appointment at {hospital_name} ({department}) on {date} at "
     "{time}. Please confirm, or ask us to find a new time.", REMINDER_BUTTONS["en"]),
    ("appointment_reminder", "whatsapp", "hi", "appointment_reminder_v1",
     "याद दिलाना: {patient_first_name}, {hospital_name} ({department}) में आपकी अपॉइंटमेंट {date} को {time} बजे "
     "है। कृपया पुष्टि करें या नया समय माँगें।", REMINDER_BUTTONS["hi"]),
    ("booking_confirmation", "sms", "en", "DLT-PLACEHOLDER-BOOKED-EN",
     "Dear {patient_first_name}, your appointment at {hospital_name} is booked for {date} at {time}. "
     "To change it call {hospital_phone}.", []),
    ("booking_confirmation", "sms", "hi", "DLT-PLACEHOLDER-BOOKED-HI",
     "प्रिय {patient_first_name}, {hospital_name} में आपकी अपॉइंटमेंट {date} को {time} बजे बुक है। बदलने के लिए "
     "{hospital_phone} पर कॉल करें।", []),
    ("appointment_reminder", "sms", "en", "DLT-PLACEHOLDER-REMIND-EN",
     "Reminder: Dear {patient_first_name}, your appointment at {hospital_name} is on {date} at {time}. "
     "To reschedule call {hospital_phone}.", []),
    ("appointment_reminder", "sms", "hi", "DLT-PLACEHOLDER-REMIND-HI",
     "याद दिलाना: प्रिय {patient_first_name}, {hospital_name} में आपकी अपॉइंटमेंट {date} को {time} बजे है। समय "
     "बदलने के लिए {hospital_phone} पर कॉल करें।", []),
    # Sent from the inbox when the 24-hour reply window has closed (Utility category).
    ("conversation_followup", "whatsapp", "en", "conversation_followup_v1",
     "Hello {patient_first_name}, {hospital_name} has replied to your message. Reply here to continue the "
     "conversation.", []),
    ("conversation_followup", "whatsapp", "hi", "conversation_followup_v1",
     "नमस्ते {patient_first_name}, {hospital_name} ने आपके संदेश का उत्तर दिया है। बातचीत जारी रखने के लिए यहाँ "
     "जवाब दें।", []),
    ("otp", "sms", "en", "DLT-PLACEHOLDER-OTP-EN",
     "{code} is your {hospital_name} verification code. It expires in {minutes} minutes. Do not share it.", []),
    ("otp", "sms", "hi", "DLT-PLACEHOLDER-OTP-HI",
     "{code} आपका {hospital_name} सत्यापन कोड है। यह {minutes} मिनट में समाप्त हो जाएगा। इसे किसी को न बताएँ।", []),
    # A few days after a visit, only to phones that agreed to follow-up messages.
    ("post_visit_followup", "whatsapp", "en", "post_visit_followup_v1",
     "Hello {patient_first_name}, thank you for visiting {hospital_name}. If you have any questions after your "
     "visit or need a follow-up appointment, reply here or call {hospital_phone}.", []),
    ("post_visit_followup", "whatsapp", "hi", "post_visit_followup_v1",
     "नमस्ते {patient_first_name}, {hospital_name} आने के लिए धन्यवाद। विज़िट के बाद कोई सवाल हो या दोबारा "
     "अपॉइंटमेंट चाहिए, तो यहाँ जवाब दें या {hospital_phone} पर कॉल करें।", []),
    ("post_visit_followup", "sms", "en", "DLT-PLACEHOLDER-FOLLOWUP-EN",
     "Dear {patient_first_name}, thank you for visiting {hospital_name}. For questions, a follow-up visit or to "
     "stop these messages, call {hospital_phone}.", []),
    ("post_visit_followup", "sms", "hi", "DLT-PLACEHOLDER-FOLLOWUP-HI",
     "प्रिय {patient_first_name}, {hospital_name} आने के लिए धन्यवाद। सवाल, दोबारा विज़िट या ये संदेश बंद कराने "
     "के लिए {hospital_phone} पर कॉल करें।", []),
    # "The doctor is running late", sent by staff to everyone still to be seen in a session.
    ("doctor_delay", "whatsapp", "en", "doctor_delay_v1",
     "Hello {patient_first_name}, your appointment today at {time} at {hospital_name} ({department}) is running "
     "about {delay_minutes} minutes late. We are sorry for the wait.", []),
    ("doctor_delay", "whatsapp", "hi", "doctor_delay_v1",
     "नमस्ते {patient_first_name}, {hospital_name} ({department}) में आज {time} बजे की आपकी अपॉइंटमेंट लगभग "
     "{delay_minutes} मिनट देर से है। प्रतीक्षा के लिए हमें खेद है।", []),
    ("doctor_delay", "sms", "en", "DLT-PLACEHOLDER-DELAY-EN",
     "Dear {patient_first_name}, your appointment at {hospital_name} today at {time} is running about "
     "{delay_minutes} min late. Sorry for the wait.", []),
    ("doctor_delay", "sms", "hi", "DLT-PLACEHOLDER-DELAY-HI",
     "प्रिय {patient_first_name}, {hospital_name} में आज {time} बजे की आपकी अपॉइंटमेंट लगभग {delay_minutes} मिनट "
     "देर से है। असुविधा के लिए खेद है।", []),
]

# Who may send each template by hand from a patient's record.
SEND_ROLES = {
    "booking_confirmation": ["AGENT", "FRONT_DESK", "SUPERVISOR"],
    "appointment_reminder": ["AGENT", "FRONT_DESK", "SUPERVISOR"],
    "post_visit_followup": ["DOCTOR", "SUPERVISOR"],
}
DESCRIPTIONS = {
    "booking_confirmation": "Booking confirmation",
    "appointment_reminder": "Appointment reminder with Confirm and Reschedule buttons",
    "conversation_followup": "Invites a reply after the 24-hour WhatsApp window has closed",
    "otp": "One-time code for the booking website",
    "post_visit_followup": "Follow-up after a visit",
    "doctor_delay": "The doctor is running late",
}


def ensure_branch(session: Session, name: str = "Main Hospital") -> Branch:
    """The hospital's one branch (the schema allows more later)."""
    branch = session.scalars(select(Branch).where(Branch.code == "MAIN")).first()
    if branch is None:
        branch = Branch(code="MAIN", name=name)
        session.add(branch)
        session.flush()
    return branch


def ensure_system_templates(session: Session) -> int:
    """The system's own message templates, in use, where none exists yet. Returns how many were added.

    WhatsApp names and DLT IDs here are what the seed registers; a real deployment replaces the
    placeholders through PMS → Message templates once Meta and DLT issue the real ones.
    """
    added = 0
    for key, channel, language, provider_id, body, buttons in TEMPLATES:
        existing = session.scalars(select(MessageTemplate).where(
            MessageTemplate.key == key, MessageTemplate.channel == channel, MessageTemplate.language == language
        )).first()
        if existing is None:
            context, purpose = SYSTEM_TEMPLATES[key]
            session.add(MessageTemplate(
                key=key, channel=channel, language=language, version=1, status="active",
                provider_template_id=provider_id, body=body, variables=variables_for(body, CONTEXTS[context]),
                buttons=buttons, purpose=purpose, category="authentication" if key == "otp" else "utility",
                send_roles=SEND_ROLES.get(key, []), description=DESCRIPTIONS[key], activated_at=timeutil.now()))
            added += 1
        elif existing.description is None:
            existing.description = DESCRIPTIONS[key]  # rows from before descriptions existed
    session.flush()
    return added


def run(session: Session) -> None:
    branch = ensure_branch(session)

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

    for email, full_name, role, phone, dept_name in STAFF:
        handle = email.split("@")[0]
        member = session.scalars(select(StaffUser).where(StaffUser.email == email)).first()
        if member is None:
            member = StaffUser(email=email, full_name=full_name, role=role, branch_id=branch.id,
                               external_sub=f"dev-{handle}", is_active=True)
            session.add(member)
        # Fill in fields added in later phases without touching anything already set.
        member.phone = member.phone or phone
        if role in ("AGENT", "SUPERVISOR"):
            member.telephony_agent_id = member.telephony_agent_id or f"agent-{handle}"
        if dept_name and member.department_id is None:
            member.department_id = departments[dept_name].id

    ensure_system_templates(session)


def main() -> None:
    if not get_settings().is_dev:
        # Its sample doctors would appear on the booking site, and its staff can't sign in anyway.
        raise SystemExit("mmpms.seed is for development only; set up a real environment with "
                         "python -m mmpms.tools.bootstrap")
    with session_scope() as session:
        run(session)
    print("Seed data is in place.")


if __name__ == "__main__":
    main()
