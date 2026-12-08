"""The patient booking website's API. No staff sign-in; patients prove their phone with an OTP."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.api.deps import DbSession, booking_session
from mmpms.api.schemas import (
    ConsentChangeIn,
    ConsentStateOut,
    DepartmentOut,
    DoctorOut,
    OtpRequestIn,
    OtpRequestOut,
    OtpVerifyIn,
    OtpVerifyOut,
    PublicAppointmentOut,
    PublicBookingIn,
    SlotOut,
)
from mmpms.api.views import public_appointment
from mmpms.audit import Actor
from mmpms.auth import BookingSession, issue_booking_session
from mmpms.config import get_settings
from mmpms.context import request_info
from mmpms.errors import BadRequest, Conflict, Forbidden, NotFound
from mmpms.models import Appointment, ContactPoint, Department, Doctor, PatientContact
from mmpms.phone import InvalidPhone, mask_phone, normalize_phone
from mmpms.services import booking, consent, otp
from mmpms.services.booking import PatientDetails
from mmpms.services.templates import format_time

router = APIRouter(prefix="/public", tags=["public booking"])

RELATION = {"self": "self", "child": "guardian", "family": "family"}


@router.get("/departments", response_model=list[DepartmentOut])
def departments(db: Session = DbSession) -> list[Department]:
    return list(db.scalars(select(Department).where(Department.is_bookable_online.is_(True))
                           .order_by(Department.name)))


def _online_doctor(db: Session, doctor_id: uuid.UUID) -> Doctor:
    """A doctor patients may book on the website: active, in a department open to online booking."""
    doctor = db.get(Doctor, doctor_id)
    department = db.get(Department, doctor.department_id) if doctor else None
    if doctor is None or not doctor.is_active or department is None or not department.is_bookable_online:
        raise NotFound("doctor not found")
    return doctor


@router.get("/doctors", response_model=list[DoctorOut])
def doctors(department_id: uuid.UUID, db: Session = DbSession) -> list[Doctor]:
    return list(db.scalars(select(Doctor).join(Department, Department.id == Doctor.department_id)
                           .where(Doctor.department_id == department_id, Doctor.is_active.is_(True),
                                  Department.is_bookable_online.is_(True))
                           .order_by(Doctor.full_name)))


@router.get("/slots", response_model=list[SlotOut])
def slots(doctor_id: uuid.UUID, day: date, db: Session = DbSession) -> list[SlotOut]:
    doctor = _online_doctor(db, doctor_id)
    return [SlotOut(starts_at=s, local_time=format_time(s)) for s in booking.available_slots(db, doctor.id, day)]


@router.post("/otp", response_model=OtpRequestOut)
def request_otp(body: OtpRequestIn, db: Session = DbSession) -> OtpRequestOut | JSONResponse:
    try:
        phone = normalize_phone(body.phone)
    except InvalidPhone as exc:
        raise BadRequest("enter a valid mobile number") from exc
    challenge, code = otp.request_code(db, phone, body.purpose, request_info.get().ip, body.language)
    if code is None:
        # Returned, not raised, so the failed attempt is saved and counts against the limits.
        return JSONResponse(status_code=503, content={"error": {
            "code": "unavailable",
            "message": "we couldn't send a code just now; try again in a minute or call the hospital"}})
    settings = get_settings()
    return OtpRequestOut(challenge_id=challenge.id, expires_in_seconds=settings.otp_ttl_minutes * 60,
                         dev_code=code if settings.env == "dev" else None)


@router.post("/otp/verify", response_model=OtpVerifyOut)
def verify_otp(body: OtpVerifyIn, db: Session = DbSession) -> OtpVerifyOut | JSONResponse:
    result = otp.verify_code(db, body.challenge_id, body.code)
    if result.error or not result.phone:
        # Returned, not raised, so the attempt count is saved.
        return JSONResponse(status_code=400, content={"error": {"code": "otp_invalid", "message": result.error}})
    booking.get_or_create_phone(db, result.phone, verified=True)
    token, ttl = issue_booking_session(result.phone, result.purpose or "booking")
    return OtpVerifyOut(token=token, expires_in_seconds=ttl, phone_masked=mask_phone(result.phone))


@router.post("/appointments", response_model=PublicAppointmentOut, status_code=201)
def book(body: PublicBookingIn, session_: BookingSession = Depends(booking_session),
         db: Session = DbSession) -> PublicAppointmentOut:
    _online_doctor(db, body.doctor_id)
    contact = booking.get_or_create_phone(db, session_.phone, verified=True)
    # One booking at a time per phone, so two requests at once can't both get under the limit.
    db.execute(select(ContactPoint.id).where(ContactPoint.id == contact.id).with_for_update())
    upcoming = db.scalar(select(func.count()).select_from(Appointment).where(
        Appointment.contact_point_id == contact.id, Appointment.source == "web",
        Appointment.status.in_(booking.ACTIVE), Appointment.starts_at > timeutil.now()))
    if upcoming >= get_settings().online_bookings_per_phone:
        raise Conflict("this phone number already has several upcoming bookings; please call the hospital to "
                       "book more", code="booking_limit")
    details = PatientDetails(full_name=body.patient.full_name, date_of_birth=body.patient.date_of_birth,
                             sex=body.patient.sex, preferred_language=body.patient.preferred_language,
                             relation=RELATION[body.booking_for])
    if details.date_of_birth > timeutil.to_local(timeutil.now()).date():
        raise BadRequest("date of birth can't be in the future")
    patient = booking.find_or_create_patient(db, contact, details, Actor.patient(None))
    actor = Actor.patient(patient.id)

    # Consent is recorded per channel and purpose, with the notice version shown on the page.
    given_by = "guardian" if body.booking_for == "child" else "self"
    for channel, chosen in (("whatsapp", body.consent.whatsapp), ("sms", body.consent.sms),
                            ("voice", body.consent.voice)):
        if chosen:
            consent.record(db, contact_point_id=contact.id, channel=channel, purpose="appointment_reminders",
                           action="granted", source="web", actor=actor, patient_id=patient.id, given_by=given_by,
                           notice_language=details.preferred_language,
                           evidence={"notice_version": body.notice_version})
        if chosen and body.consent.follow_up and channel in ("whatsapp", "sms"):
            consent.record(db, contact_point_id=contact.id, channel=channel, purpose="follow_up_care",
                           action="granted", source="web", actor=actor, patient_id=patient.id, given_by=given_by,
                           notice_language=details.preferred_language,
                           evidence={"notice_version": body.notice_version})

    appointment = booking.book(db, doctor_id=body.doctor_id, starts_at=body.starts_at, patient=patient,
                               contact=contact, source="web", actor=actor)
    return public_appointment(db, appointment)


def _own_appointment(db: Session, session_: BookingSession, appointment_id: uuid.UUID) -> Appointment:
    appointment = booking.get_appointment(db, appointment_id, lock=True)
    contact = booking.get_or_create_phone(db, session_.phone)
    if appointment.contact_point_id != contact.id:
        raise Forbidden("this booking belongs to another phone number")
    return appointment


@router.get("/my-appointments", response_model=list[PublicAppointmentOut])
def my_appointments(session_: BookingSession = Depends(booking_session),
                    db: Session = DbSession) -> list[PublicAppointmentOut]:
    contact = booking.get_or_create_phone(db, session_.phone)
    rows = db.scalars(select(Appointment).where(
        Appointment.contact_point_id == contact.id, Appointment.starts_at > timeutil.now(),
        Appointment.status.in_(booking.ACTIVE)).order_by(Appointment.starts_at)).all()
    return [public_appointment(db, a) for a in rows]


@router.post("/appointments/{appointment_id}/cancel", response_model=PublicAppointmentOut)
def cancel(appointment_id: uuid.UUID, session_: BookingSession = Depends(booking_session),
           db: Session = DbSession) -> PublicAppointmentOut:
    appointment = _own_appointment(db, session_, appointment_id)
    booking.cancel(db, appointment, Actor.patient(appointment.patient_id), "cancelled by patient online")
    return public_appointment(db, appointment)


@router.get("/consents", response_model=list[ConsentStateOut])
def consents(session_: BookingSession = Depends(booking_session),
             db: Session = DbSession) -> list[ConsentStateOut]:
    contact = booking.get_or_create_phone(db, session_.phone)
    state = consent.current_state(db, contact.id)
    return [ConsentStateOut(channel=c, purpose=p, action=a) for (c, p), a in sorted(state.items())]


@router.post("/consents", response_model=list[ConsentStateOut])
def change_consent(body: ConsentChangeIn, session_: BookingSession = Depends(booking_session),
                   db: Session = DbSession) -> list[ConsentStateOut]:
    contact = booking.get_or_create_phone(db, session_.phone)
    patient_ids = db.scalars(select(PatientContact.patient_id)
                             .where(PatientContact.contact_point_id == contact.id)).all()
    patient_id = patient_ids[0] if len(patient_ids) == 1 else None
    consent.record(db, contact_point_id=contact.id, channel=body.channel, purpose=body.purpose, action=body.action,
                   source="web", actor=Actor.patient(patient_id), patient_id=patient_id,
                   evidence={"verified_by": "otp"})
    state = consent.current_state(db, contact.id)
    return [ConsentStateOut(channel=c, purpose=p, action=a) for (c, p), a in sorted(state.items())]

