"""Restricted records and break-glass access.

A patient's record is restricted when they have an appointment in a sensitive department, for
everyone except doctors of that department. Staff can still find the patient and book for them,
but opening the record, its timeline, or a call recording needs a break-glass grant:
  - a reason from a short list plus a note
  - a fresh sign-in (password and MFA within the last few minutes)
  - access to that one patient for 30 minutes
Access is never held up waiting for approval; every grant alerts the privacy officer straight away
and is reviewed afterwards. Every view during a grant carries the grant's ID in the audit log.
"""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.config import get_settings
from mmpms.context import request_info
from mmpms.errors import BadRequest, Forbidden, NotFound
from mmpms.models import AccessGrant, Appointment, Department
from mmpms.roles import BREAK_GLASS, Role

log = logging.getLogger(__name__)

REASONS = ("emergency_treatment", "patient_on_line", "clinical_handover", "other")
FREQUENT_USE = 3  # grants in 7 days before the user is flagged


def sensitive_departments(session: Session, patient_id: uuid.UUID) -> set[uuid.UUID]:
    return set(session.scalars(
        select(Department.id).join(Appointment, Appointment.department_id == Department.id)
        .where(Appointment.patient_id == patient_id, Department.is_sensitive.is_(True))
    ))


def is_restricted(session: Session, principal: StaffPrincipal, patient_id: uuid.UUID) -> bool:
    departments = sensitive_departments(session, patient_id)
    if not departments:
        return False
    return not (principal.role == Role.DOCTOR and principal.department_id in departments)


def can_see_department(session: Session, principal: StaffPrincipal, appointment: Appointment,
                       department: Department) -> bool:
    """Whether lists may show which doctor and department an appointment is with.

    The department of a sensitive appointment is the sensitive fact, so lists show it only to that
    department's doctors and to staff holding a break-glass grant for the patient. Everyone else
    sees the time, the status and that the appointment is restricted.
    """
    if not department.is_sensitive:
        return True
    if principal.role == Role.DOCTOR and principal.department_id == department.id:
        return True
    return active_grant(session, principal.id, appointment.patient_id) is not None


def active_grant(session: Session, staff_id: uuid.UUID, patient_id: uuid.UUID) -> AccessGrant | None:
    return session.scalars(
        select(AccessGrant).where(AccessGrant.staff_id == staff_id, AccessGrant.patient_id == patient_id,
                                  AccessGrant.expires_at > timeutil.now())
        .order_by(AccessGrant.expires_at.desc()).limit(1)
    ).first()


def require_access(session: Session, principal: StaffPrincipal, patient_id: uuid.UUID) -> uuid.UUID | None:
    """Return the grant ID to put in the audit log, None if no grant is needed, or refuse."""
    if not is_restricted(session, principal, patient_id):
        return None
    grant = active_grant(session, principal.id, patient_id)
    if grant is None:
        raise Forbidden("this record is restricted; use break-glass access if you need it for care",
                        code="restricted_record")
    return grant.id


def require_access_to_all(session: Session, principal: StaffPrincipal,
                          patient_ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID | None]:
    """Like require_access, for something that belongs to several patients at once (a call from a
    shared phone): every restricted one among them needs a grant. Returns each patient's grant ID
    (None where no grant was needed), so the audit log can name every patient concerned."""
    return {patient_id: require_access(session, principal, patient_id) for patient_id in patient_ids}


def break_glass(session: Session, principal: StaffPrincipal, patient_id: uuid.UUID, reason_code: str,
                reason_text: str) -> AccessGrant:
    settings = get_settings()
    now = timeutil.now()
    if principal.role not in BREAK_GLASS:
        raise Forbidden("your role does not use patient records")
    if reason_code not in REASONS or len(reason_text.strip()) < 5:
        raise BadRequest("choose a reason and add a short note")
    if not is_restricted(session, principal, patient_id):
        raise BadRequest("you can already open this record")
    fresh_after = now - timedelta(minutes=settings.break_glass_reauth_minutes)
    if principal.auth_time is None or principal.auth_time < fresh_after:
        raise Forbidden("sign in again to confirm it's you", code="reauth_required")

    info = request_info.get()
    grant = AccessGrant(staff_id=principal.id, patient_id=patient_id, reason_code=reason_code,
                        reason_text=reason_text.strip()[:500], granted_at=now,
                        expires_at=now + timedelta(minutes=settings.break_glass_minutes),
                        auth_time=principal.auth_time, ip=info.ip, user_agent=info.user_agent)
    session.add(grant)
    session.flush()
    audit.record(session, Actor.staff(principal.id), "break_glass.granted", entity_type="access_grant",
                 entity_id=grant.id, patient_id=patient_id, grant_id=grant.id,
                 details={"reason": reason_code, "minutes": settings.break_glass_minutes})

    # CloudWatch turns these log lines into an immediate alert to the privacy officer.
    log.warning("BREAK_GLASS_ALERT grant=%s staff=%s patient=%s reason=%s", grant.id, principal.id, patient_id,
                reason_code)
    recent = session.scalar(select(func.count()).select_from(AccessGrant).where(
        AccessGrant.staff_id == principal.id, AccessGrant.granted_at > now - timedelta(days=7)))
    if recent > FREQUENT_USE:
        log.warning("BREAK_GLASS_FREQUENT staff=%s grants_in_7_days=%s", principal.id, recent)
    return grant


def review(session: Session, reviewer: StaffPrincipal, grant_id: uuid.UUID, outcome: str, note: str) -> AccessGrant:
    grant = session.get(AccessGrant, grant_id, with_for_update=True)
    if grant is None:
        raise NotFound("grant not found")
    if outcome not in ("justified", "not_justified"):
        raise BadRequest("outcome must be justified or not_justified")
    if grant.staff_id == reviewer.id:
        raise Forbidden("you can't review your own access")
    grant.review_status, grant.review_note = outcome, note.strip()[:1000]
    grant.reviewed_by_staff_id, grant.reviewed_at = reviewer.id, timeutil.now()
    audit.record(session, Actor.staff(reviewer.id), "break_glass.reviewed", entity_type="access_grant",
                 entity_id=grant.id, details={"outcome": outcome})
    return grant
