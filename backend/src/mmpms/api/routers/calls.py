"""Staff API for calls, recordings, agent presence and break-glass access."""

import uuid
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.api.deps import DbSession, staff_with
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.errors import Conflict, Forbidden, NotFound
from mmpms.infra import get_recording_store
from mmpms.models import AccessGrant, Call, ContactPoint, Patient, PatientContact, StaffUser
from mmpms.phone import mask_phone
from mmpms.roles import (
    BREAK_GLASS,
    CLICK_TO_CALL,
    PLAY_ALL_RECORDINGS,
    PLAY_RECORDINGS,
    REVIEW_BREAK_GLASS,
    SEE_PRESENCE,
    VIEW_PATIENTS,
)
from mmpms.services import access, calls, presence

router = APIRouter(prefix="/api", tags=["calls and access"])


class CallOut(BaseModel):
    id: uuid.UUID
    direction: str
    status: str
    started_at: datetime
    answered_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    phone_masked: str | None
    agent_name: str | None
    has_recording: bool
    recording_expired: bool  # deleted under the retention rule, not never recorded


class StartCallIn(BaseModel):
    patient_id: uuid.UUID
    contact_point_id: uuid.UUID


class PlaybackOut(BaseModel):
    url: str
    expires_in_seconds: int


class BreakGlassIn(BaseModel):
    reason_code: Literal["emergency_treatment", "patient_on_line", "clinical_handover", "other"]
    reason_text: str = Field(min_length=5, max_length=500)


class GrantOut(BaseModel):
    id: uuid.UUID
    staff_id: uuid.UUID
    staff_name: str
    patient_id: uuid.UUID
    patient_mrn: str
    reason_code: str
    reason_text: str
    granted_at: datetime
    expires_at: datetime
    review_status: str
    review_note: str | None


class ReviewIn(BaseModel):
    outcome: Literal["justified", "not_justified"]
    note: str = Field(default="", max_length=1000)


class PresenceOut(BaseModel):
    staff_id: uuid.UUID
    name: str
    status: str
    last_seen: datetime | None


def _call_out(db: Session, call: Call) -> CallOut:
    contact = db.get(ContactPoint, call.contact_point_id) if call.contact_point_id else None
    agent = db.get(StaffUser, call.agent_staff_id) if call.agent_staff_id else None
    return CallOut(id=call.id, direction=call.direction, status=call.status, started_at=call.started_at,
                   answered_at=call.answered_at, ended_at=call.ended_at, duration_seconds=call.duration_seconds,
                   phone_masked=mask_phone(contact.value) if contact else None,
                   agent_name=agent.full_name if agent else None, has_recording=call.recording_status == "stored",
                   recording_expired=call.recording_status == "expired")


# ------------------------------------------------------------------ calls
@router.post("/calls", response_model=CallOut, status_code=201)
def start_call(body: StartCallIn, principal: StaffPrincipal = Depends(staff_with(CLICK_TO_CALL)),
               db: Session = DbSession) -> CallOut:
    if db.get(Patient, body.patient_id) is None:
        raise NotFound("patient not found")
    return _call_out(db, calls.click_to_call(db, principal, body.patient_id, body.contact_point_id))


@router.get("/patients/{patient_id}/calls", response_model=list[CallOut])
def patient_calls(patient_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(VIEW_PATIENTS)),
                  db: Session = DbSession) -> list[CallOut]:
    grant_id = access.require_access(db, principal, patient_id)
    rows = db.scalars(select(Call).where(Call.patient_id == patient_id).order_by(Call.started_at.desc()).limit(50))
    audit.record(db, Actor.staff(principal.id), "patient.calls_viewed", entity_type="patient", entity_id=patient_id,
                 patient_id=patient_id, grant_id=grant_id)
    return [_call_out(db, c) for c in rows]


@router.post("/calls/{call_id}/recording", response_model=PlaybackOut)
def play_recording(call_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(PLAY_RECORDINGS)),
                   db: Session = DbSession) -> PlaybackOut:
    settings = get_settings()
    call = db.get(Call, call_id)
    if call is None or call.recording_status != "stored" or not call.recording_key:
        raise NotFound("no recording for this call")
    if principal.role not in PLAY_ALL_RECORDINGS:
        recent = call.started_at > timeutil.now() - timedelta(days=settings.agent_recording_days)
        if call.agent_staff_id != principal.id or not recent:
            days = settings.agent_recording_days
            raise Forbidden(f"agents can play only their own calls from the last {days} days")
    if call.patient_id:
        concerned = {call.patient_id: access.require_access(db, principal, call.patient_id)}
    else:
        # A call from a shared phone isn't linked to one patient, but may be about any of them.
        on_phone = list(db.scalars(select(PatientContact.patient_id)
                                   .where(PatientContact.contact_point_id == call.contact_point_id))
                        ) if call.contact_point_id else []
        concerned = access.require_access_to_all(db, principal, on_phone)

    # Logged before any link exists, once per patient the call may concern (so each one's audit trail
    # shows it), with the grant used for that patient. If this write fails, no link is issued.
    for patient_id, grant_id in (concerned or {None: None}).items():
        audit.record(db, Actor.staff(principal.id), "recording.played", entity_type="call", entity_id=call.id,
                     patient_id=patient_id, grant_id=grant_id)
    db.flush()
    return PlaybackOut(url=get_recording_store().presigned_get(call.recording_key, settings.recording_url_seconds),
                       expires_in_seconds=settings.recording_url_seconds)


# ------------------------------------------------------------------ presence (supervisors)
@router.get("/presence", response_model=list[PresenceOut])
def presence_board(_: StaffPrincipal = Depends(staff_with(SEE_PRESENCE)),
                   db: Session = DbSession) -> list[PresenceOut]:
    state = presence.snapshot()
    out = []
    for staff in db.scalars(select(StaffUser).where(StaffUser.role.in_(("AGENT", "SUPERVISOR")),
                                                    StaffUser.is_active.is_(True)).order_by(StaffUser.full_name)):
        item = state.get(str(staff.id), {})
        seen = item.get("last_seen")
        out.append(PresenceOut(staff_id=staff.id, name=staff.full_name, status=item.get("status", "offline"),
                               last_seen=datetime.fromtimestamp(seen, timeutil.now().tzinfo) if seen else None))
    return out


# ------------------------------------------------------------------ break-glass
@router.post("/patients/{patient_id}/break-glass", response_model=GrantOut, status_code=201)
def break_glass(patient_id: uuid.UUID, body: BreakGlassIn,
                principal: StaffPrincipal = Depends(staff_with(BREAK_GLASS)), db: Session = DbSession) -> GrantOut:
    if db.get(Patient, patient_id) is None:
        raise NotFound("patient not found")
    return _grant_out(db, access.break_glass(db, principal, patient_id, body.reason_code, body.reason_text))


@router.get("/break-glass", response_model=list[GrantOut])
def grants(status: Literal["pending", "justified", "not_justified"] = "pending",
           limit: int = Query(default=100, le=500),
           principal: StaffPrincipal = Depends(staff_with(REVIEW_BREAK_GLASS)),
           db: Session = DbSession) -> list[GrantOut]:
    rows = db.scalars(select(AccessGrant).where(AccessGrant.review_status == status)
                      .order_by(AccessGrant.granted_at).limit(limit))
    audit.record(db, Actor.staff(principal.id), "break_glass.listed", details={"status": status})
    return [_grant_out(db, g) for g in rows]


@router.post("/break-glass/{grant_id}/review", response_model=GrantOut)
def review_grant(grant_id: uuid.UUID, body: ReviewIn,
                 principal: StaffPrincipal = Depends(staff_with(REVIEW_BREAK_GLASS)),
                 db: Session = DbSession) -> GrantOut:
    grant = db.get(AccessGrant, grant_id)
    if grant is not None and grant.review_status != "pending":
        raise Conflict("this grant has already been reviewed")
    return _grant_out(db, access.review(db, principal, grant_id, body.outcome, body.note))


def _grant_out(db: Session, grant: AccessGrant) -> GrantOut:
    staff = db.get(StaffUser, grant.staff_id)
    patient = db.get(Patient, grant.patient_id)
    assert staff is not None and patient is not None
    return GrantOut(id=grant.id, staff_id=staff.id, staff_name=staff.full_name, patient_id=patient.id,
                    patient_mrn=patient.mrn, reason_code=grant.reason_code, reason_text=grant.reason_text,
                    granted_at=grant.granted_at, expires_at=grant.expires_at, review_status=grant.review_status,
                    review_note=grant.review_note)
