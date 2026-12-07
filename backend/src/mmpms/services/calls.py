"""Calls: inbound events from the telephony provider, click-to-call, and recordings."""

import dataclasses
import hashlib
import logging
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import SYSTEM, Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.errors import BadRequest, Conflict, DomainError
from mmpms.infra import get_recording_store
from mmpms.models import (
    Appointment,
    Call,
    CallTask,
    ContactPoint,
    Department,
    Doctor,
    Patient,
    PatientContact,
    ScheduledJob,
    StaffUser,
    WebhookEvent,
)
from mmpms.phone import InvalidPhone, mask_phone, normalize_phone
from mmpms.providers.factory import get_telephony
from mmpms.providers.telephony import CallEvent, TelephonyError
from mmpms.services import booking, presence, reminders
from mmpms.services.templates import format_date, format_time

log = logging.getLogger(__name__)

STAGE_STATUS = {"incoming": "ringing", "answered": "in_progress"}
UNANSWERED = ("no_answer", "busy", "failed")
# How far an agent's ring may fall short of, or run past, the full ring time and still count as a
# miss: webhooks arrive a little after the event, and phones don't stop ringing to the second.
RING_EARLY_SECONDS = 3
RING_LATE_SECONDS = 10

# Read out by Exotel's reminder flow. Only the hospital, date and time, in case someone else answers.
REMINDER_SCRIPT = {
    "en": "Hello. This is {hospital} with a reminder of an appointment on {date} at {time}. "
          "Press 1 to confirm. Press 2 to speak to us about a new time. Press 3 to cancel.",
    "hi": "नमस्ते। यह {hospital} की ओर से {date} को {time} बजे की अपॉइंटमेंट का रिमाइंडर है। "
          "पुष्टि के लिए 1 दबाएँ। नए समय के बारे में हमसे बात करने के लिए 2 दबाएँ। रद्द करने के लिए 3 दबाएँ।",
}


# ------------------------------------------------------------------ storing webhook events (api side)
def store_events(session: Session, events: list[CallEvent]) -> list[int]:
    provider = get_telephony().name
    ids = []
    for event in events:
        new_id = session.scalar(
            pg_insert(WebhookEvent)
            .values(provider=provider, event_key=event.event_key,
                    payload={"kind": "call", "event": dataclasses.asdict(event)})
            .on_conflict_do_nothing(index_elements=["provider", "event_key"])
            .returning(WebhookEvent.id)
        )
        if new_id is not None:
            ids.append(new_id)
    return ids


# ------------------------------------------------------------------ applying events (worker side)
def _phone(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return normalize_phone(raw)
    except InvalidPhone:
        return None


def _find_agent(session: Session, raw: str | None) -> StaffUser | None:
    """The staff member a provider event names, by their provider agent ID or by their phone."""
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    matches = [StaffUser.telephony_agent_id == raw]  # agent IDs are often not phone numbers
    phone = _phone(raw)
    if phone:
        matches.append(StaffUser.phone == phone)
    return session.scalars(
        select(StaffUser).where(or_(*matches), StaffUser.is_active.is_(True))
        .order_by((StaffUser.telephony_agent_id == raw).desc().nulls_last())  # an ID match wins
        .limit(1)
    ).first()


def _get_or_create_call(session: Session, event: CallEvent) -> Call:
    provider = get_telephony().name
    session.execute(
        pg_insert(Call).values(provider=provider, provider_call_id=event.provider_call_id,
                               direction=event.direction or "inbound", status="ringing", started_at=timeutil.now())
        .on_conflict_do_nothing(index_elements=["provider", "provider_call_id"],
                                index_where=Call.provider_call_id.is_not(None))
    )
    return session.scalars(select(Call).where(Call.provider == provider,
                                              Call.provider_call_id == event.provider_call_id)
                           .with_for_update()).one()


def screen_pop(session: Session, call: Call) -> dict[str, Any]:
    """What the agent sees when they pick up. Never includes the full phone number."""
    contact = session.get(ContactPoint, call.contact_point_id) if call.contact_point_id else None
    patients = []
    if contact:
        for patient in session.scalars(select(Patient).join(PatientContact, PatientContact.patient_id == Patient.id)
                                       .where(PatientContact.contact_point_id == contact.id)
                                       .order_by(Patient.full_name)):
            upcoming = session.scalars(select(Appointment).where(
                Appointment.patient_id == patient.id, Appointment.status.in_(booking.ACTIVE),
                Appointment.starts_at > timeutil.now()).order_by(Appointment.starts_at).limit(1)).first()
            doctor = session.get(Doctor, upcoming.doctor_id) if upcoming else None
            department = session.get(Department, upcoming.department_id) if upcoming else None
            sensitive = bool(department and department.is_sensitive)  # agents are never that department's doctors
            patients.append({
                "id": str(patient.id), "name": patient.full_name, "mrn": patient.mrn,
                "next_appointment": {"starts_at": upcoming.starts_at.isoformat(),
                                     "doctor": doctor.full_name if doctor and not sensitive else None,
                                     "restricted": sensitive} if upcoming else None,
            })
    return {
        "type": "screen_pop", "call_id": str(call.id), "direction": call.direction,
        "phone_masked": mask_phone(contact.value) if contact else "unknown number",
        "ivr_choice": call.ivr_choice, "patients": patients,
    }


def apply_event(session: Session, event: CallEvent) -> str:
    call = _get_or_create_call(session, event)
    now = timeutil.now()

    if event.kind == "incoming":
        phone = _phone(event.from_phone)
        if phone and call.contact_point_id is None:
            contact = booking.get_or_create_phone(session, phone)
            call.contact_point_id = contact.id
            linked = session.scalars(select(PatientContact.patient_id)
                                     .where(PatientContact.contact_point_id == contact.id)).all()
            call.patient_id = linked[0] if len(linked) == 1 else None  # never guess on a shared phone
        call.ivr_choice = event.ivr_choice or call.ivr_choice
        call.status = STAGE_STATUS["incoming"] if call.status in ("initiated", "ringing") else call.status
        return "call ringing"

    if event.kind == "answered":
        agent = _find_agent(session, event.agent_phone)
        if call.contact_point_id is None and call.direction == "inbound" and _phone(event.from_phone):
            call.contact_point_id = booking.get_or_create_phone(session, _phone(event.from_phone) or "").id
        call.status, call.answered_at = "in_progress", call.answered_at or now
        if agent:
            call.agent_staff_id = agent.id
            presence.call_answered(agent.id)
            if call.direction == "inbound" or call.purpose == "reminder":  # reminder callers who pressed 2
                presence.publish(screen_pop(session, call), staff_id=agent.id)
        return "call answered"

    if event.kind == "agent_missed":
        agent = _find_agent(session, event.agent_phone)
        if agent:
            presence.agent_missed(agent.id)
        return "agent missed"

    if event.kind == "agent_dialled":
        agent = _find_agent(session, event.agent_phone)
        if agent and event.at:
            presence.leg_dialled(event.provider_call_id, agent.id, event.at)
        return "agent ringing"

    if event.kind == "agent_ended":
        # Exotel reports the end of every agent leg. The agent who took the call goes into wrap-up
        # even if the end-of-call webhook never comes. A miss is judged from this agent's own leg,
        # never from what other events say (they may be handled in any order, and the account may
        # not send Answered events): only a ring that lasted the full ring time counts. A shorter
        # one ended because a colleague answered or the caller hung up; a much longer one means
        # the agent was talking.
        agent = _find_agent(session, event.agent_phone)
        if agent is None:
            return "agent leg ended (unknown agent)"
        if call.agent_staff_id == agent.id:
            presence.call_ended(agent.id)
            return "agent finished the call"
        rang = presence.leg_ring_seconds(event.provider_call_id, agent.id, event.at) if event.at else None
        full_ring = get_settings().agent_ring_seconds
        if rang is not None and full_ring - RING_EARLY_SECONDS <= rang <= full_ring + RING_LATE_SECONDS:
            presence.agent_missed(agent.id)
            return "agent missed"
        return "agent's ringing stopped"

    if event.kind == "keypress":
        return _reminder_keypress(session, call, event)

    if event.kind == "completed":
        call.status = event.status or "completed"
        call.ended_at = now
        call.duration_seconds = event.duration_seconds
        if call.agent_staff_id is None and call.direction == "inbound" and call.status == "completed":
            # Without Answered events, the Passthru after the Connect applet is the only word on who
            # talked to the caller: DialCallStatus completed, with the agent in DialWhomNumber.
            agent = _find_agent(session, event.agent_phone)
            if agent:
                call.agent_staff_id = agent.id
                # DialCallDuration includes the ringing, so this is when the agent's phone was dialled.
                call.answered_at = max(call.started_at, now - timedelta(seconds=event.duration_seconds or 0))
        if call.purpose == "reminder" and call.agent_staff_id is None:
            # A hang-up after the message counts as reached; only unanswered calls are retried.
            return after_unanswered_reminder(session, call) if call.status in UNANSWERED else "reminder call reached"
        if call.agent_staff_id:
            presence.call_ended(call.agent_staff_id)
            presence.publish({"type": "call_ended", "call_id": str(call.id)}, staff_id=call.agent_staff_id)
        if event.recording_url and call.recording_status in ("none", "failed"):
            call.recording_status = "pending"
            session.execute(
                pg_insert(ScheduledJob).values(kind="fetch_recording", run_at=now, call_id=call.id,
                                               payload={"url": event.recording_url},
                                               dedupe_key=f"recording:{call.id}", status="pending")
                .on_conflict_do_nothing(index_elements=["dedupe_key"])
            )
        if call.direction == "outbound" and call.status in ("no_answer", "busy", "failed") and call.patient_id:
            session.execute(pg_insert(CallTask).values(patient_id=call.patient_id, reason="outbound_unanswered",
                                                       status="open").on_conflict_do_nothing())
        return f"call {call.status}"
    return "ignored"


def process_event(session: Session, event: dict[str, Any]) -> None:
    apply_event(session, CallEvent(**event))


# ------------------------------------------------------------------ click-to-call
def click_to_call(session: Session, principal: StaffPrincipal, patient_id: uuid.UUID,
                  contact_point_id: uuid.UUID) -> Call:
    staff = session.get(StaffUser, principal.id)
    if staff is None or not staff.phone:
        raise BadRequest("add your desk or mobile number to your staff profile before calling")
    if session.get(PatientContact, (patient_id, contact_point_id)) is None:
        raise BadRequest("that phone number is not linked to this patient")
    contact = session.get(ContactPoint, contact_point_id)
    assert contact is not None

    call = Call(direction="outbound", provider=get_telephony().name, contact_point_id=contact.id,
                patient_id=patient_id, agent_staff_id=staff.id, status="initiated", started_at=timeutil.now())
    session.add(call)
    session.flush()
    settings = get_settings()
    callback = f"{settings.public_api_url}/webhooks/telephony/completed?token={settings.telephony_webhook_token}"
    try:
        # The patient's number is read here on the server; it never goes to the agent's browser.
        call.provider_call_id = get_telephony().connect_call(staff.phone, contact.value, callback)
    except TelephonyError as exc:
        raise Conflict(f"the call could not be started: {exc}", code="call_failed") from exc
    audit.record(session, Actor.staff(principal.id), "call.started", entity_type="call", entity_id=call.id,
                 patient_id=patient_id, details={"direction": "outbound"})
    return call


# ------------------------------------------------------------------ recordings
def _allowed_recording_url(url: str) -> bool:
    """Only fetch from the provider's known recording locations, over HTTPS.

    This stops a forged webhook from making the worker request internal addresses (SSRF). The URL
    is parsed and compared by host, port and path, so tricks that pass a plain text prefix check
    (https://allowed.example@evil.example/, https://allowed.example.evil.example/, /../) don't work.
    """
    if "\\" in url or any(ord(ch) < 33 for ch in url):
        return False
    try:
        target = urlsplit(url)
        target_port = target.port
    except ValueError:
        return False
    if target.scheme != "https" or not target.hostname or target.username is not None or target.password is not None:
        return False
    segments = unquote(target.path).split("/")
    if ".." in segments or "." in segments:
        return False
    for prefix in get_settings().recording_url_prefixes:
        allowed = urlsplit(prefix)
        folder = allowed.path if allowed.path.endswith("/") else allowed.path + "/"
        if (allowed.scheme == "https" and target.hostname == allowed.hostname and target_port == allowed.port
                and target.path.startswith(folder)):
            return True
    return False


def fetch_recording(session: Session, job: ScheduledJob) -> None:
    call = session.get(Call, job.call_id, with_for_update=True)
    if call is None:
        job.status, job.result = "skipped", "call missing"
        return
    url = str(job.payload.get("url", ""))
    if not _allowed_recording_url(url):
        call.recording_status = "failed"
        job.status, job.result = "failed", "recording URL is not on the allowed list"
        log.warning("refused recording URL for call %s", call.id)
        return

    settings = get_settings()
    data = get_telephony().download_recording(url, settings.recording_max_bytes)
    digest = hashlib.sha256(data).hexdigest()
    key = f"recordings/{call.started_at:%Y/%m}/{call.id}.mp3"
    get_recording_store().put(key, data, "audio/mpeg")
    call.recording_status, call.recording_key = "stored", key
    call.recording_sha256, call.recording_bytes = digest, len(data)
    deleted = get_telephony().delete_recording(call.provider_call_id or "")
    audit.record(session, SYSTEM, "recording.stored", entity_type="call", entity_id=call.id,
                 patient_id=call.patient_id, details={"bytes": len(data), "provider_copy_deleted": deleted})
    job.status, job.result = "done", "stored" + ("; provider copy deleted" if deleted else "")



# ------------------------------------------------------------------ automated reminder calls
def start_voice_reminder(session: Session, appointment: Appointment, contact: ContactPoint, patient: Patient,
                         attempt: int) -> str:
    settings = get_settings()
    call = Call(direction="outbound", provider=get_telephony().name, contact_point_id=contact.id,
                patient_id=patient.id, purpose="reminder", appointment_id=appointment.id, attempt=attempt,
                status="initiated", started_at=timeutil.now())
    session.add(call)
    session.flush()
    callback = f"{settings.public_api_url}/webhooks/telephony/completed?token={settings.telephony_webhook_token}"
    try:
        call.provider_call_id = get_telephony().start_reminder_call(contact.value, callback)
    except TelephonyError as exc:
        log.warning("reminder call for appointment %s failed to start: %s", appointment.id, exc)
        call.status = "failed"
        return after_unanswered_reminder(session, call)
    audit.record(session, SYSTEM, "reminder_call.started", entity_type="call", entity_id=call.id,
                 patient_id=patient.id, details={"attempt": attempt})
    return f"reminder call placed (attempt {attempt})"


def after_unanswered_reminder(session: Session, call: Call) -> str:
    """No answer or busy: one retry later, then an SMS (or the call list if SMS isn't allowed)."""
    appointment = session.get(Appointment, call.appointment_id) if call.appointment_id else None
    if appointment is None or appointment.status not in booking.ACTIVE or appointment.starts_at <= timeutil.now():
        return "reminder call unanswered; appointment no longer active"
    if call.attempt < 2:
        run_at = timeutil.now() + timedelta(minutes=get_settings().voice_retry_minutes)
        session.execute(
            pg_insert(ScheduledJob).values(
                kind="voice_reminder", run_at=run_at, appointment_id=appointment.id, status="pending",
                payload={"attempt": call.attempt + 1},
                dedupe_key=f"voice:{appointment.id}:{appointment.starts_at.isoformat()}:{call.attempt + 1}")
            .on_conflict_do_nothing(index_elements=["dedupe_key"])
        )
        return "reminder call unanswered; one retry booked"
    return "reminder call unanswered twice; " + reminders.send_sms_reminder(session, appointment)


def _reminder_keypress(session: Session, call: Call, event: CallEvent) -> str:
    digits, step = (event.ivr_choice or "").strip(), event.step or "menu"
    call.keypress = f"{step}:{digits}"[:20]
    appointment = session.get(Appointment, call.appointment_id, with_for_update=True) if call.appointment_id else None
    if call.purpose != "reminder" or appointment is None:
        return "keypress ignored"
    actor = Actor.patient(call.patient_id)
    try:
        if step == "menu" and digits == "1":
            booking.confirm(session, appointment, actor, source="voice")
            return "appointment confirmed"
        if step == "menu" and digits == "2":
            # The Exotel flow puts the patient through to the agents' queue; this keeps a record.
            reminders.open_call_task(session, appointment, "reschedule_request")
            return "reschedule requested"
        if step == "confirm_cancel" and digits == "3":
            # Cancelling takes two presses: the flow asks "press 3 again" before sending this step.
            booking.cancel(session, appointment, actor, "cancelled by the patient on a reminder call")
            return "appointment cancelled"
    except DomainError:
        return "appointment changed"
    return "no action"


def reminder_script(session: Session, provider_call_id: str) -> str:
    call = session.scalars(select(Call).where(Call.provider_call_id == provider_call_id,
                                              Call.purpose == "reminder")).first()
    appointment = session.get(Appointment, call.appointment_id) if call and call.appointment_id else None
    patient = session.get(Patient, appointment.patient_id) if appointment else None
    if appointment is None or patient is None:
        return "Hello. Please call the hospital about your appointment. Thank you."
    language = patient.preferred_language if patient.preferred_language in REMINDER_SCRIPT else "en"
    return REMINDER_SCRIPT[language].format(hospital=get_settings().hospital_name,
                                            date=format_date(appointment.starts_at, language),
                                            time=format_time(appointment.starts_at, language))


# ------------------------------------------------------------------ clean-up when an end event is lost
STALE_CALL_HOURS = 4
BUSY_GRACE = timedelta(minutes=2)


def reconcile_stale(session: Session) -> dict[str, int]:
    """If the provider's hang-up webhook never arrives, nothing else would ever close the call or free
    the agent. Run every minute: close calls open for hours, and move agents who show as busy with no
    active call back to away (they choose "available" again themselves)."""
    now = timeutil.now()
    stale = session.scalars(select(Call).where(
        Call.status.in_(("initiated", "ringing", "in_progress")),
        Call.started_at < now - timedelta(hours=STALE_CALL_HOURS),
    ).with_for_update(skip_locked=True)).all()
    for call in stale:
        call.status = "failed"
        log.warning("closed call %s: no end event within %s hours", call.id, STALE_CALL_HOURS)

    freed = 0
    for staff_id, status in presence.valkey().hgetall(presence.STATUS).items():
        if status != "busy":
            continue
        active = session.scalar(select(Call.id).where(
            Call.agent_staff_id == uuid.UUID(staff_id),
            or_(Call.status == "in_progress", Call.answered_at > now - BUSY_GRACE),
        ).limit(1))
        if active is None:
            presence.set_status(uuid.UUID(staff_id), "away")
            presence.publish({"type": "missed_call", "message": "Your last call ended without a signal from the "
                              "phone system, so you've been set to away."}, uuid.UUID(staff_id))
            freed += 1
    return {"stale_calls": len(stale), "freed_agents": freed}
