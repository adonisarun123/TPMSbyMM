"""Hospital setup and staff management. Admins only; admins never see patient data."""

import logging
import uuid
from dataclasses import dataclass
from datetime import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from mmpms import audit
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.db import after_commit
from mmpms.errors import BadRequest, Conflict, NotFound
from mmpms.infra import get_queue
from mmpms.models import Branch, Department, Doctor, DoctorSchedule, StaffUser
from mmpms.phone import InvalidPhone, normalize_phone
from mmpms.roles import TAKE_CALLS, Role
from mmpms.services import presence
from mmpms.services.identity import get_identity

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScheduleBlock:
    weekday: int
    start_time: time
    end_time: time
    slot_minutes: int


def _phone(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return normalize_phone(raw)
    except InvalidPhone as exc:
        raise BadRequest("enter a valid phone number") from exc


def _staff(session: Session, staff_id: uuid.UUID) -> StaffUser:
    member = session.get(StaffUser, staff_id, with_for_update=True)
    if member is None:
        raise NotFound("staff member not found")
    return member


def _department_or_none(session: Session, department_id: uuid.UUID | None) -> uuid.UUID | None:
    if department_id and session.get(Department, department_id) is None:
        raise BadRequest("department not found")
    return department_id


def _sensitive_access(session: Session, member: StaffUser) -> Department | None:
    """The sensitive department whose restricted records this account opens without break-glass."""
    if member.role != Role.DOCTOR or not member.department_id or not member.is_active:
        return None
    department = session.get(Department, member.department_id)
    return department if department is not None and department.is_sensitive else None


def _alert_if_granted(session: Session, admin: StaffPrincipal, member: StaffUser, before: Department | None) -> None:
    """An admin who creates or moves a doctor into a sensitive department gives that account every
    restricted record there, with no break-glass. Nothing stops it, so the privacy officer hears at once."""
    after = _sensitive_access(session, member)
    if after is None or (before is not None and before.id == after.id):
        return
    # CloudWatch alerts the privacy officer on this phrase, as it does for break-glass.
    log.warning("SENSITIVE_ACCESS_GRANTED staff=%s department=%s by=%s", member.id, after.name, admin.id)
    audit.record(session, Actor.staff(admin.id), "staff.sensitive_access_granted", entity_type="staff",
                 entity_id=member.id, details={"department": after.name})


def _go_offline(staff_id: uuid.UUID) -> None:
    try:
        if presence.get_status(staff_id) != "offline":
            presence.set_status(staff_id, "offline")
    except Exception:  # noqa: BLE001 - Valkey being down mustn't block an admin action
        log.warning("could not set %s offline in presence", staff_id)


# ------------------------------------------------------------------ staff
def create_staff(session: Session, admin: StaffPrincipal, *, email: str, full_name: str, role: str,
                 phone: str | None, department_id: uuid.UUID | None) -> StaffUser:
    email = email.strip().lower()
    if role not in Role.__members__:
        raise BadRequest("unknown role")
    if session.scalars(select(StaffUser).where(StaffUser.email == email)).first():
        raise Conflict("someone already has this email address")
    member = StaffUser(email=email, full_name=full_name.strip(), role=role, branch_id=admin.branch_id,
                       phone=_phone(phone), department_id=_department_or_none(session, department_id),
                       is_active=True)
    if role in TAKE_CALLS:
        member.telephony_agent_id = None  # set once the agent exists in Exotel
    member.external_sub = get_identity().create_user(email, member.full_name, role)
    session.add(member)
    session.flush()
    audit.record(session, Actor.staff(admin.id), "staff.created", entity_type="staff", entity_id=member.id,
                 details={"role": role})
    _alert_if_granted(session, admin, member, None)
    return member


def update_staff(session: Session, admin: StaffPrincipal, staff_id: uuid.UUID, *, full_name: str | None = None,
                 role: str | None = None, phone: str | None = None, department_id: uuid.UUID | None = None,
                 telephony_agent_id: str | None = None) -> StaffUser:
    member = _staff(session, staff_id)
    before = _sensitive_access(session, member)
    old_agent_id, old_phone = member.telephony_agent_id, member.phone
    changes: dict[str, object] = {}
    if full_name is not None and full_name.strip() != member.full_name:
        member.full_name = changes["full_name"] = full_name.strip()
    if role is not None and role != member.role:
        if role not in Role.__members__:
            raise BadRequest("unknown role")
        if member.id == admin.id:
            raise BadRequest("you can't change your own role")
        get_identity().change_role(member.email, member.role, role)
        changes["role"] = f"{member.role} -> {role}"
        if member.role in TAKE_CALLS and role not in TAKE_CALLS:
            _go_offline(member.id)
        member.role = role
    if phone is not None:
        member.phone = _phone(phone)
        changes["phone"] = "changed"
    if department_id is not None:
        member.department_id = _department_or_none(session, department_id)
        changes["department"] = str(department_id)
    if telephony_agent_id is not None:
        member.telephony_agent_id = telephony_agent_id.strip() or None
        changes["telephony_agent_id"] = member.telephony_agent_id
    if changes:
        audit.record(session, Actor.staff(admin.id), "staff.updated", entity_type="staff", entity_id=member.id,
                     details=changes)
        _alert_if_granted(session, admin, member, before)
    if member.role in TAKE_CALLS and (member.telephony_agent_id, member.phone) != (old_agent_id, old_phone):
        # Exotel must follow at once: the new phone or Exotel user gets the agent's current status,
        # and a replaced Exotel user is switched off. Sent after commit, so the worker reads the change.
        message = {"type": "agent_availability", "staff_id": str(member.id),
                   "previous_agent_id": old_agent_id if old_agent_id != member.telephony_agent_id else None}
        after_commit(session, lambda: get_queue().send(message))
    return member


def set_active(session: Session, admin: StaffPrincipal, staff_id: uuid.UUID, active: bool) -> StaffUser:
    member = _staff(session, staff_id)
    if member.id == admin.id:
        raise BadRequest("you can't disable your own account")
    if member.is_active == active:
        return member
    before = _sensitive_access(session, member)
    member.is_active = active
    if active:
        get_identity().enable(member.email)
    else:
        # Blocked at once: every request checks is_active, and Cognito revokes their refresh tokens.
        get_identity().disable(member.email)
        _go_offline(member.id)
    audit.record(session, Actor.staff(admin.id), "staff.enabled" if active else "staff.disabled",
                 entity_type="staff", entity_id=member.id)
    _alert_if_granted(session, admin, member, before)
    return member


def reset_mfa(session: Session, admin: StaffPrincipal, staff_id: uuid.UUID) -> None:
    member = _staff(session, staff_id)
    get_identity().reset_mfa(member.email)
    audit.record(session, Actor.staff(admin.id), "staff.mfa_reset", entity_type="staff", entity_id=member.id)


# ------------------------------------------------------------------ departments, doctors, schedules
def save_department(session: Session, admin: StaffPrincipal, department_id: uuid.UUID | None, *, name: str,
                    public_name: str | None, is_sensitive: bool, is_bookable_online: bool) -> Department:
    name = name.strip()
    public_name = (public_name or "").strip() or name
    if is_sensitive and public_name.lower() == name.lower():
        raise BadRequest("a sensitive department needs a neutral public name for patient messages")
    if department_id is None:
        branch_id = admin.branch_id or session.scalars(select(Branch.id)).first()
        dept = Department(branch_id=branch_id, name=name, public_name=public_name, is_sensitive=is_sensitive,
                          is_bookable_online=is_bookable_online)
        session.add(dept)
        action = "department.created"
    else:
        dept = session.get(Department, department_id, with_for_update=True)
        if dept is None:
            raise NotFound("department not found")
        if dept.is_sensitive and not is_sensitive:
            # Every restricted record of this department opens to all staff from now on.
            log.warning("SENSITIVE_ACCESS_GRANTED department=%s is no longer sensitive by=%s", dept.name, admin.id)
        dept.name, dept.public_name = name, public_name
        dept.is_sensitive, dept.is_bookable_online = is_sensitive, is_bookable_online
        action = "department.updated"
    session.flush()
    audit.record(session, Actor.staff(admin.id), action, entity_type="department", entity_id=dept.id,
                 details={"sensitive": is_sensitive, "online": is_bookable_online})
    return dept


def save_doctor(session: Session, admin: StaffPrincipal, doctor_id: uuid.UUID | None, *, full_name: str,
                department_id: uuid.UUID, is_active: bool) -> Doctor:
    dept = session.get(Department, department_id)
    if dept is None:
        raise BadRequest("department not found")
    if doctor_id is None:
        doctor = Doctor(branch_id=dept.branch_id, department_id=dept.id, full_name=full_name.strip(),
                        is_active=is_active)
        session.add(doctor)
        action = "doctor.created"
    else:
        doctor = session.get(Doctor, doctor_id, with_for_update=True)
        if doctor is None:
            raise NotFound("doctor not found")
        doctor.full_name, doctor.department_id, doctor.branch_id = full_name.strip(), dept.id, dept.branch_id
        doctor.is_active = is_active
        action = "doctor.updated"
    session.flush()
    audit.record(session, Actor.staff(admin.id), action, entity_type="doctor", entity_id=doctor.id,
                 details={"active": is_active})
    return doctor


def replace_schedule(session: Session, admin: StaffPrincipal, doctor_id: uuid.UUID,
                     blocks: list[ScheduleBlock]) -> list[DoctorSchedule]:
    """Replace a doctor's weekly hours. Existing appointments are not touched."""
    if session.get(Doctor, doctor_id) is None:
        raise NotFound("doctor not found")
    by_day: dict[int, list[ScheduleBlock]] = {}
    for b in blocks:
        if not 0 <= b.weekday <= 6 or b.end_time <= b.start_time or not 5 <= b.slot_minutes <= 120:
            raise BadRequest("each block needs a weekday 0-6, an end after its start, and 5-120 minute slots")
        by_day.setdefault(b.weekday, []).append(b)
    for day_blocks in by_day.values():
        day_blocks.sort(key=lambda b: b.start_time)
        for earlier, later in zip(day_blocks, day_blocks[1:], strict=False):
            if later.start_time < earlier.end_time:
                raise BadRequest("blocks on the same day can't overlap")

    session.execute(delete(DoctorSchedule).where(DoctorSchedule.doctor_id == doctor_id))
    rows = [DoctorSchedule(doctor_id=doctor_id, weekday=b.weekday, start_time=b.start_time, end_time=b.end_time,
                           slot_minutes=b.slot_minutes) for b in blocks]
    session.add_all(rows)
    session.flush()
    audit.record(session, Actor.staff(admin.id), "doctor.schedule_replaced", entity_type="doctor",
                 entity_id=doctor_id, details={"blocks": len(rows)})
    return rows
