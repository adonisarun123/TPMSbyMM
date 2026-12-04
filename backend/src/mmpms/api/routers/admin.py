"""Admin API: staff accounts, departments, doctors and their weekly hours."""

import uuid
from datetime import datetime, time
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms.api.deps import DbSession, staff_with
from mmpms.auth import StaffPrincipal
from mmpms.models import Department, Doctor, DoctorSchedule, StaffUser
from mmpms.phone import mask_phone
from mmpms.roles import MANAGE_SETUP, MANAGE_STAFF
from mmpms.services import admin
from mmpms.services.admin import ScheduleBlock

router = APIRouter(prefix="/api/admin", tags=["admin"])
RoleName = Literal["ADMIN", "SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR", "AUDITOR"]


class StaffDetailOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool
    phone_masked: str | None
    department_id: uuid.UUID | None
    telephony_agent_id: str | None
    last_sign_in: datetime | None


class StaffCreateIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    role: RoleName
    phone: str | None = None
    department_id: uuid.UUID | None = None


class StaffUpdateIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: RoleName | None = None
    phone: str | None = None
    department_id: uuid.UUID | None = None
    telephony_agent_id: str | None = Field(default=None, max_length=80)


class DepartmentIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    public_name: str | None = Field(default=None, max_length=80)
    is_sensitive: bool = False
    is_bookable_online: bool = True


class DepartmentAdminOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    public_name: str
    is_sensitive: bool
    is_bookable_online: bool


class DoctorIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    department_id: uuid.UUID
    is_active: bool = True


class DoctorAdminOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    full_name: str
    department_id: uuid.UUID
    is_active: bool


class ScheduleBlockIO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    slot_minutes: int = Field(ge=5, le=120)


def _staff_out(member: StaffUser) -> StaffDetailOut:
    return StaffDetailOut(id=member.id, email=member.email, full_name=member.full_name, role=member.role,
                          is_active=member.is_active, phone_masked=mask_phone(member.phone) if member.phone else None,
                          department_id=member.department_id, telephony_agent_id=member.telephony_agent_id,
                          last_sign_in=member.last_auth_time)


# ------------------------------------------------------------------ staff
@router.get("/staff", response_model=list[StaffDetailOut])
def list_staff(_: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)), db: Session = DbSession) -> list[StaffDetailOut]:
    return [_staff_out(m) for m in db.scalars(select(StaffUser).order_by(StaffUser.full_name))]


@router.post("/staff", response_model=StaffDetailOut, status_code=201)
def create_staff(body: StaffCreateIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)),
                 db: Session = DbSession) -> StaffDetailOut:
    return _staff_out(admin.create_staff(db, principal, email=body.email, full_name=body.full_name, role=body.role,
                                         phone=body.phone, department_id=body.department_id))


@router.post("/staff/{staff_id}", response_model=StaffDetailOut)
def update_staff(staff_id: uuid.UUID, body: StaffUpdateIn,
                 principal: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)),
                 db: Session = DbSession) -> StaffDetailOut:
    return _staff_out(admin.update_staff(db, principal, staff_id, full_name=body.full_name, role=body.role,
                                         phone=body.phone, department_id=body.department_id,
                                         telephony_agent_id=body.telephony_agent_id))


@router.post("/staff/{staff_id}/disable", response_model=StaffDetailOut)
def disable_staff(staff_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)),
                  db: Session = DbSession) -> StaffDetailOut:
    return _staff_out(admin.set_active(db, principal, staff_id, False))


@router.post("/staff/{staff_id}/enable", response_model=StaffDetailOut)
def enable_staff(staff_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)),
                 db: Session = DbSession) -> StaffDetailOut:
    return _staff_out(admin.set_active(db, principal, staff_id, True))


@router.post("/staff/{staff_id}/reset-mfa", status_code=204)
def reset_mfa(staff_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_STAFF)),
              db: Session = DbSession) -> None:
    admin.reset_mfa(db, principal, staff_id)


# ------------------------------------------------------------------ departments and doctors
@router.get("/departments", response_model=list[DepartmentAdminOut])
def departments(_: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)), db: Session = DbSession) -> list[Department]:
    return list(db.scalars(select(Department).order_by(Department.name)))


@router.post("/departments", response_model=DepartmentAdminOut, status_code=201)
def create_department(body: DepartmentIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
                      db: Session = DbSession) -> Department:
    return admin.save_department(db, principal, None, **body.model_dump())


@router.post("/departments/{department_id}", response_model=DepartmentAdminOut)
def update_department(department_id: uuid.UUID, body: DepartmentIn,
                      principal: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
                      db: Session = DbSession) -> Department:
    return admin.save_department(db, principal, department_id, **body.model_dump())


@router.get("/doctors", response_model=list[DoctorAdminOut])
def doctors(_: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)), db: Session = DbSession) -> list[Doctor]:
    return list(db.scalars(select(Doctor).order_by(Doctor.full_name)))


@router.post("/doctors", response_model=DoctorAdminOut, status_code=201)
def create_doctor(body: DoctorIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
                  db: Session = DbSession) -> Doctor:
    return admin.save_doctor(db, principal, None, **body.model_dump())


@router.post("/doctors/{doctor_id}", response_model=DoctorAdminOut)
def update_doctor(doctor_id: uuid.UUID, body: DoctorIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
                  db: Session = DbSession) -> Doctor:
    return admin.save_doctor(db, principal, doctor_id, **body.model_dump())


@router.get("/doctors/{doctor_id}/schedule", response_model=list[ScheduleBlockIO])
def schedule(doctor_id: uuid.UUID, _: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
             db: Session = DbSession) -> list[DoctorSchedule]:
    return list(db.scalars(select(DoctorSchedule).where(DoctorSchedule.doctor_id == doctor_id)
                           .order_by(DoctorSchedule.weekday, DoctorSchedule.start_time)))


@router.put("/doctors/{doctor_id}/schedule", response_model=list[ScheduleBlockIO])
def replace_schedule(doctor_id: uuid.UUID, body: list[ScheduleBlockIO],
                     principal: StaffPrincipal = Depends(staff_with(MANAGE_SETUP)),
                     db: Session = DbSession) -> list[DoctorSchedule]:
    return admin.replace_schedule(db, principal, doctor_id, [ScheduleBlock(**b.model_dump()) for b in body])
