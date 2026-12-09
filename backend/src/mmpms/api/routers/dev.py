"""Development helpers: sign in as a seeded staff member, see what the mock providers sent, and
simulate provider webhooks. Mounted only when MMPMS_ENV is dev or test."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms.api.deps import DbSession
from mmpms.api.routers.webhooks import store_and_queue
from mmpms.api.schemas import StaffOut
from mmpms.auth import issue_dev_token
from mmpms.errors import NotFound
from mmpms.models import Message, MessageTemplate, StaffUser
from mmpms.providers import get_sms, get_whatsapp

router = APIRouter(prefix="/dev", tags=["development only"])


class DevLoginIn(BaseModel):
    staff_id: uuid.UUID


class SimulateIn(BaseModel):
    events: list[dict[str, Any]]


@router.get("/staff", response_model=list[StaffOut])
def staff(db: Session = DbSession) -> list[StaffUser]:
    return list(db.scalars(select(StaffUser).where(StaffUser.is_active.is_(True)).order_by(StaffUser.role)))


@router.post("/login")
def login(body: DevLoginIn, db: Session = DbSession) -> dict[str, str]:
    member = db.get(StaffUser, body.staff_id)
    if member is None or not member.is_active:
        raise NotFound("staff member not found")
    return {"access_token": issue_dev_token(member)}


@router.get("/outbox")
def outbox(db: Session = DbSession) -> list[dict[str, Any]]:
    """The 50 most recent messages in either direction. The worker sends from its own process,
    so this reads the database rather than the mock providers' memory. OTP codes are never
    stored; in development the booking site shows them instead."""
    rows = db.scalars(select(Message).order_by(Message.created_at.desc()).limit(50)).all()
    template_ids = {m.template_id for m in rows if m.template_id}
    keys = dict(db.execute(select(MessageTemplate.id, MessageTemplate.key)
                           .where(MessageTemplate.id.in_(template_ids))).tuples().all()) if template_ids else {}
    return [{
        "id": str(m.id), "at": m.created_at.isoformat(), "direction": m.direction, "channel": m.channel,
        "template": keys.get(m.template_id),
        "status": m.status, "provider_message_id": m.provider_message_id, "variables": m.variables,
        "text": m.body_text, "button": m.button_payload, "fallback": m.fallback_state,
        "appointment_id": str(m.appointment_id) if m.appointment_id else None,
    } for m in rows]


@router.post("/simulate/{channel}")
def simulate(channel: Literal["whatsapp", "sms"], body: SimulateIn) -> dict[str, int]:
    provider = get_whatsapp() if channel == "whatsapp" else get_sms()
    stored = store_and_queue(provider.name, provider.parse_webhook({"events": body.events}))
    return {"stored": stored}
