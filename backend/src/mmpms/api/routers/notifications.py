"""Sending approved templates by hand from a patient's record, and "doctor is running late" notices.

The checks (consent, template, role, values, sending hours, duplicates) are in
services/notifications.py.
"""

import uuid
from datetime import time

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from mmpms.api.deps import DbSession, staff_with
from mmpms.api.schemas import (
    DelayDoctorOut,
    DelayNoticeOut,
    DelaySendIn,
    DelaySentOut,
    DelaySessionOut,
    PreviewOut,
    SendIn,
    SendOptionAppointmentOut,
    SendOptionContactOut,
    SendOptionsOut,
    SendOptionTemplateOut,
    SentOut,
)
from mmpms.api.views import staff_appointment
from mmpms.auth import StaffPrincipal
from mmpms.errors import BadRequest
from mmpms.roles import SEND_DELAY_NOTICES, SEND_NOTIFICATIONS
from mmpms.services import notifications

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("/options", response_model=SendOptionsOut)
def options(patient_id: uuid.UUID = Query(), principal: StaffPrincipal = Depends(staff_with(SEND_NOTIFICATIONS)),
            db: Session = DbSession) -> SendOptionsOut:
    found = notifications.options(db, principal, patient_id)
    appointments = []
    for appointment in found["appointments"]:
        view = staff_appointment(db, appointment, principal)  # sensitive departments stay masked
        appointments.append(SendOptionAppointmentOut(id=appointment.id, starts_at=appointment.starts_at,
                                                     status=appointment.status, doctor_name=view.doctor_name,
                                                     department_name=view.department_name))
    return SendOptionsOut(language=found["language"],
                          contacts=[SendOptionContactOut(**c) for c in found["contacts"]],
                          templates=[SendOptionTemplateOut(**t) for t in found["templates"]],
                          appointments=appointments)


def _request(body: SendIn) -> dict[str, object]:
    return {"patient_id": body.patient_id, "contact_point_id": body.contact_point_id, "key": body.template_key,
            "channels": list(body.channels), "appointment_id": body.appointment_id}


@router.post("/preview", response_model=list[PreviewOut])
def preview(body: SendIn, principal: StaffPrincipal = Depends(staff_with(SEND_NOTIFICATIONS)),
            db: Session = DbSession) -> list[PreviewOut]:
    prepared = notifications.prepare(db, principal, **_request(body))  # type: ignore[arg-type]
    return [PreviewOut(channel=t.channel, language=t.language, text=r.text) for t, r, _ in prepared.sends]


@router.post("/send", response_model=list[SentOut])
def send(body: SendIn, principal: StaffPrincipal = Depends(staff_with(SEND_NOTIFICATIONS)),
         db: Session = DbSession) -> list[SentOut]:
    sent = notifications.send(db, principal, **_request(body))
    return [SentOut(channel=m.channel, status=m.status, error_code=m.error_code) for m in sent]


@router.get("/delay", response_model=list[DelayDoctorOut])
def delay_overview(principal: StaffPrincipal = Depends(staff_with(SEND_DELAY_NOTICES)),
                   db: Session = DbSession) -> list[DelayDoctorOut]:
    return [
        DelayDoctorOut(
            doctor_id=d["doctor_id"], doctor_name=d["doctor_name"], department_name=d["department_name"],
            sessions=[DelaySessionOut(start=s["start"].strftime("%H:%M"), end=s["end"].strftime("%H:%M"),
                                      off_schedule=s["off_schedule"], waiting=s["waiting"], reachable=s["reachable"],
                                      last_notice=DelayNoticeOut(**s["last_notice"]) if s["last_notice"] else None)
                      for s in d["sessions"]])
        for d in notifications.delay_overview(db, principal)
    ]


@router.post("/bulk-delay", response_model=DelaySentOut)
def bulk_delay(body: DelaySendIn, principal: StaffPrincipal = Depends(staff_with(SEND_DELAY_NOTICES)),
               db: Session = DbSession) -> DelaySentOut:
    try:
        start = time.fromisoformat(body.session_start)
    except ValueError:
        raise BadRequest("session_start is a time like 09:30") from None
    result = notifications.send_delay(db, principal, doctor_id=body.doctor_id, session_start=start,
                                      delay_minutes=body.delay_minutes)
    batch = result.batch
    return DelaySentOut(recipients=batch.recipients, sent=batch.sent, failed=batch.failed,
                        not_reached=batch.not_reached, not_reached_times=result.not_reached,
                        failed_times=result.failed)
