"""Turning rows into API responses."""

from sqlalchemy.orm import Session

from mmpms.api.schemas import AppointmentOut, PublicAppointmentOut
from mmpms.auth import StaffPrincipal
from mmpms.models import Appointment, ContactPoint, Department, Doctor, Patient
from mmpms.phone import mask_phone
from mmpms.services import access

RESTRICTED = "Restricted"


def staff_appointment(session: Session, appointment: Appointment, principal: StaffPrincipal) -> AppointmentOut:
    patient = session.get(Patient, appointment.patient_id)
    doctor = session.get(Doctor, appointment.doctor_id)
    department = session.get(Department, appointment.department_id)
    contact = session.get(ContactPoint, appointment.contact_point_id)
    assert patient and doctor and department and contact
    visible = access.can_see_department(session, principal, appointment, department)
    return AppointmentOut(
        id=appointment.id, patient_id=patient.id, patient_name=patient.full_name, mrn=patient.mrn,
        doctor_id=doctor.id if visible else None, doctor_name=doctor.full_name if visible else RESTRICTED,
        department_name=department.name if visible else RESTRICTED, restricted=not visible,
        starts_at=appointment.starts_at, ends_at=appointment.ends_at, status=appointment.status,
        source=appointment.source, contact_point_id=contact.id, contact_masked=mask_phone(contact.value),
    )


def public_appointment(session: Session, appointment: Appointment) -> PublicAppointmentOut:
    patient = session.get(Patient, appointment.patient_id)
    doctor = session.get(Doctor, appointment.doctor_id)
    department = session.get(Department, appointment.department_id)
    assert patient and doctor and department
    return PublicAppointmentOut(
        id=appointment.id, reference=str(appointment.id)[:8].upper(), starts_at=appointment.starts_at,
        ends_at=appointment.ends_at, status=appointment.status, doctor_name=doctor.full_name,
        # The public name, as in messages: anyone holding a shared phone can open My bookings.
        department_name=department.public_name, patient_first_name=patient.full_name.split()[0],
    )
