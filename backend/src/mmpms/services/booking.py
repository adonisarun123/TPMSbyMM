"""Patients, slots and appointments."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.config import get_settings
from mmpms.errors import BadRequest, Conflict, NotFound
from mmpms.models import Appointment, ContactPoint, Doctor, DoctorSchedule, Patient, PatientContact
from mmpms.services import reminders

ACTIVE = ("booked", "confirmed")


@dataclass(frozen=True)
class PatientDetails:
    full_name: str
    date_of_birth: date | None
    sex: str = "unknown"
    preferred_language: str = "en"
    relation: str = "self"  # how the phone's owner relates to this patient


# ------------------------------------------------------------------ contact points and patients
def get_or_create_phone(session: Session, e164: str, *, verified: bool = False) -> ContactPoint:
    session.execute(
        pg_insert(ContactPoint).values(kind="phone", value=e164)
        .on_conflict_do_nothing(index_elements=["kind", "value"])
    )
    contact = session.scalars(
        select(ContactPoint).where(ContactPoint.kind == "phone", ContactPoint.value == e164)
    ).one()
    if verified and contact.verified_at is None:
        contact.verified_at = timeutil.now()
    return contact


def _normal_name(name: str) -> str:
    return " ".join(name.lower().split())


def find_or_create_patient(session: Session, contact: ContactPoint, details: PatientDetails, actor: Actor) -> Patient:
    """Reuse a patient only on an exact name and date-of-birth match among those linked to this phone.

    Several people can share one phone, so anything less certain creates a new record for
    staff to merge later, rather than attaching an appointment to the wrong person.
    """
    linked = session.scalars(
        select(Patient).join(PatientContact, PatientContact.patient_id == Patient.id)
        .where(PatientContact.contact_point_id == contact.id)
    ).all()
    for patient in linked:
        if _normal_name(patient.full_name) == _normal_name(details.full_name) and \
                patient.date_of_birth == details.date_of_birth:
            return patient

    patient = Patient(
        full_name=" ".join(details.full_name.split()), date_of_birth=details.date_of_birth, sex=details.sex,
        preferred_language=details.preferred_language,
    )
    session.add(patient)
    session.flush()
    session.add(PatientContact(patient_id=patient.id, contact_point_id=contact.id, relation=details.relation,
                               is_primary=not linked))
    audit.record(session, actor, "patient.created", entity_type="patient", entity_id=patient.id,
                 patient_id=patient.id)
    return patient


# ------------------------------------------------------------------ slots
def _slot_map(session: Session, doctor: Doctor, day: date) -> dict[datetime, int]:
    """Open slots for one local day, mapped to their length in minutes."""
    settings = get_settings()
    now = timeutil.now()
    today = timeutil.to_local(now).date()
    if day < today or day > today + timedelta(days=settings.booking_horizon_days):
        return {}
    earliest = now + timedelta(minutes=settings.booking_lead_minutes)

    slots: dict[datetime, int] = {}
    schedules = session.scalars(
        select(DoctorSchedule).where(DoctorSchedule.doctor_id == doctor.id, DoctorSchedule.weekday == day.weekday())
    ).all()
    for schedule in schedules:
        step = timedelta(minutes=schedule.slot_minutes)
        current = timeutil.local_datetime(day, schedule.start_time)
        end = timeutil.local_datetime(day, schedule.end_time)
        while current + step <= end:
            if current >= earliest:
                slots[current.astimezone(UTC)] = schedule.slot_minutes
            current += step
    if not slots:
        return {}

    taken = session.scalars(
        select(Appointment.starts_at).where(
            Appointment.doctor_id == doctor.id, Appointment.status.in_(ACTIVE),
            Appointment.starts_at >= min(slots), Appointment.starts_at <= max(slots),
        )
    ).all()
    for start in taken:
        slots.pop(start.astimezone(UTC), None)
    return slots


def get_doctor(session: Session, doctor_id: uuid.UUID) -> Doctor:
    doctor = session.get(Doctor, doctor_id)
    if doctor is None or not doctor.is_active:
        raise NotFound("doctor not found")
    return doctor


def available_slots(session: Session, doctor_id: uuid.UUID, day: date) -> list[datetime]:
    return sorted(_slot_map(session, get_doctor(session, doctor_id), day))


def _slot_minutes(session: Session, doctor: Doctor, starts_at: datetime) -> int:
    if starts_at.tzinfo is None:
        raise BadRequest("start time must include a time zone")
    starts_at = starts_at.astimezone(UTC)
    minutes = _slot_map(session, doctor, timeutil.to_local(starts_at).date()).get(starts_at)
    if minutes is None:
        raise Conflict("that time is not available; please choose another slot", code="slot_unavailable")
    return minutes


# ------------------------------------------------------------------ appointments
def book(
    session: Session,
    *,
    doctor_id: uuid.UUID,
    starts_at: datetime,
    patient: Patient,
    contact: ContactPoint,
    source: str,
    actor: Actor,
    staff_id: uuid.UUID | None = None,
) -> Appointment:
    doctor = get_doctor(session, doctor_id)
    minutes = _slot_minutes(session, doctor, starts_at)
    appointment = Appointment(
        patient_id=patient.id, doctor_id=doctor.id, department_id=doctor.department_id, branch_id=doctor.branch_id,
        contact_point_id=contact.id, starts_at=starts_at.astimezone(UTC),
        ends_at=starts_at.astimezone(UTC) + timedelta(minutes=minutes), status="booked", source=source,
        booked_by_staff_id=staff_id,
    )
    try:
        with session.begin_nested():
            session.add(appointment)
            session.flush()
    except IntegrityError as exc:
        # Someone else took the slot between the check and the insert.
        raise Conflict("that time was just taken; please choose another slot", code="slot_unavailable") from exc

    reminders.plan_for_appointment(session, appointment)
    audit.record(session, actor, "appointment.booked", entity_type="appointment", entity_id=appointment.id,
                 patient_id=patient.id, details={"source": source, "starts_at": appointment.starts_at.isoformat()})
    return appointment


def get_appointment(session: Session, appointment_id: uuid.UUID, *, lock: bool = False) -> Appointment:
    appointment = session.get(Appointment, appointment_id, with_for_update=lock)
    if appointment is None:
        raise NotFound("appointment not found")
    return appointment


def confirm(session: Session, appointment: Appointment, actor: Actor, source: str) -> bool:
    """Mark as confirmed and stop the remaining reminders. Returns False if it was already confirmed."""
    if appointment.status == "confirmed":
        return False
    if appointment.status != "booked" or appointment.starts_at <= timeutil.now():
        raise Conflict("this appointment can no longer be confirmed", code="appointment_changed")
    appointment.status = "confirmed"
    appointment.confirmed_at = timeutil.now()
    reminders.cancel_pending(session, appointment.id, "appointment confirmed",
                             kinds=("send_reminder", "voice_reminder"))
    audit.record(session, actor, "appointment.confirmed", entity_type="appointment", entity_id=appointment.id,
                 patient_id=appointment.patient_id, details={"source": source})
    return True


def cancel(session: Session, appointment: Appointment, actor: Actor, reason: str) -> None:
    if appointment.status not in ACTIVE:
        raise Conflict("this appointment is not active", code="appointment_changed")
    appointment.status = "cancelled"
    appointment.cancelled_at = timeutil.now()
    appointment.cancel_reason = reason[:200]
    reminders.cancel_pending(session, appointment.id, "appointment cancelled")
    audit.record(session, actor, "appointment.cancelled", entity_type="appointment", entity_id=appointment.id,
                 patient_id=appointment.patient_id, details={"reason": reason[:200]})


def reschedule(session: Session, appointment: Appointment, new_start: datetime, actor: Actor) -> None:
    if appointment.status not in ACTIVE:
        raise Conflict("this appointment is not active", code="appointment_changed")
    doctor = get_doctor(session, appointment.doctor_id)
    minutes = _slot_minutes(session, doctor, new_start)
    previous = appointment.starts_at
    try:
        with session.begin_nested():
            appointment.starts_at = new_start.astimezone(UTC)
            appointment.ends_at = appointment.starts_at + timedelta(minutes=minutes)
            appointment.status = "booked"
            appointment.confirmed_at = None
            session.flush()
    except IntegrityError as exc:
        raise Conflict("that time was just taken; please choose another slot", code="slot_unavailable") from exc

    reminders.cancel_pending(session, appointment.id, "appointment rescheduled")
    reminders.plan_for_appointment(session, appointment)
    audit.record(session, actor, "appointment.rescheduled", entity_type="appointment", entity_id=appointment.id,
                 patient_id=appointment.patient_id,
                 details={"from": previous.isoformat(), "to": appointment.starts_at.isoformat()})


def record_outcome(session: Session, appointment: Appointment, actor: Actor, staff_id: uuid.UUID, outcome: str) -> None:
    """The front desk marks a visit attended or a no-show, on or after the appointment."""
    if appointment.status not in ACTIVE:
        raise Conflict("this appointment is not active", code="appointment_changed")
    now = timeutil.now()
    if outcome == "attended":
        if timeutil.to_local(appointment.starts_at).date() > timeutil.to_local(now).date():
            raise Conflict("a visit can't be marked attended before its day")
        appointment.status, appointment.attended_at = "completed", now
    elif outcome == "no_show":
        if appointment.starts_at > now:
            raise Conflict("a no-show can only be recorded after the appointment time")
        appointment.status = "no_show"
    else:
        raise BadRequest("outcome must be attended or no_show")
    appointment.status_changed_by_staff_id = staff_id
    reminders.cancel_pending(session, appointment.id, f"appointment {appointment.status}")
    if outcome == "attended":
        reminders.plan_follow_up(session, appointment)
    audit.record(session, actor, f"appointment.{outcome}", entity_type="appointment", entity_id=appointment.id,
                 patient_id=appointment.patient_id)
