"""Writing audit entries. Every entry is saved in the same transaction as the change it describes."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mmpms.context import request_info
from mmpms.models import AuditLog


@dataclass(frozen=True)
class Actor:
    type: str  # staff | patient | system | provider
    id: str | None = None

    @staticmethod
    def staff(staff_id: uuid.UUID) -> "Actor":
        return Actor("staff", str(staff_id))

    @staticmethod
    def patient(patient_id: uuid.UUID | None) -> "Actor":
        return Actor("patient", str(patient_id) if patient_id else None)


SYSTEM = Actor("system", "platform")


def record(
    session: Session,
    actor: Actor,
    action: str,
    *,
    entity_type: str | None = None,
    entity_id: object | None = None,
    patient_id: uuid.UUID | None = None,
    grant_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    info = request_info.get()
    session.add(
        AuditLog(
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            patient_id=patient_id,
            grant_id=grant_id,
            ip=info.ip,
            user_agent=info.user_agent,
            details=details or {},
        )
    )
