"""Turning rows into API responses."""

from sqlalchemy.orm import Session

from mmpms.api.schemas import AppointmentOut, PublicAppointmentOut
from mmpms.models import Appointment, ContactPoint, Department, Doctor, Patient
from mmpms.phone import mask_phone


def staff_appointment(session: Session, appointment: Appointment) -> AppointmentOut:
    patient = session.get(Patient, appointment.patient_id)
    doctor = session.get(Doctor, appointment.doctor_id)
    department = session.get(Department, appointment.department_id)
    contact = session.get(ContactPoint, appointment.contact_point_id)
    assert patient and doctor and department and contact
    return AppointmentOut(
        id=appointment.id, patient_id=patient.id, patient_name=patient.full_name, mrn=patient.mrn,
        doctor_id=doctor.id, doctor_name=doctor.full_name, department_name=department.name,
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
        department_name=department.name, patient_first_name=patient.full_name.split()[0],
    )
