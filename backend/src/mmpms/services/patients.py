"""Merging duplicate patient records.

Duplicates mostly come from shared phones: booking only reuses a record on an exact name and
date-of-birth match, so a typo makes a second record. A supervisor merges them. Appointments,
messages, calls, call-list tasks, data requests and phone links move to the surviving record.
The merged record stays, pointing at the survivor, because its consent history and audit entries
can never be rewritten; readers follow the pointer.
"""

import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.errors import BadRequest, Conflict, NotFound
from mmpms.models import Appointment, Call, CallTask, DataRequest, Message, Patient, PatientContact


def merge(session: Session, actor: Actor, source_id: uuid.UUID, target_id: uuid.UUID) -> Patient:
    if source_id == target_id:
        raise BadRequest("choose two different records")
    source = session.get(Patient, source_id, with_for_update=True)
    target = session.get(Patient, target_id, with_for_update=True)
    if source is None or target is None:
        raise NotFound("patient not found")
    if source.merged_into_id:
        raise Conflict("this record has already been merged")
    if target.merged_into_id:
        raise BadRequest("merge into the record that is being kept, not one that was merged away")

    for model in (Appointment, Message, Call, CallTask, DataRequest):
        session.execute(update(model).where(model.patient_id == source.id).values(patient_id=target.id))
    target_links = set(session.scalars(select(PatientContact.contact_point_id)
                                       .where(PatientContact.patient_id == target.id)))
    for link in session.scalars(select(PatientContact).where(PatientContact.patient_id == source.id)).all():
        if link.contact_point_id in target_links:
            session.delete(link)
        else:
            session.execute(update(PatientContact).where(
                PatientContact.patient_id == source.id, PatientContact.contact_point_id == link.contact_point_id
            ).values(patient_id=target.id, is_primary=False))
    source.merged_into_id, source.merged_at = target.id, timeutil.now()
    audit.record(session, actor, "patient.merged", entity_type="patient", entity_id=target.id, patient_id=target.id,
                 details={"merged_from": str(source.id), "merged_from_mrn": source.mrn})
    return target
