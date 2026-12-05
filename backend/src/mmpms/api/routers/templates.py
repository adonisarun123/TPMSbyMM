"""Message templates: ADMIN drafts (maker), AUDITOR approves (checker), ADMIN turns on after Meta / DLT.

No patient data here. The rules are in services/template_admin.py.
"""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms.api.deps import DbSession, staff_with
from mmpms.api.schemas import (
    TemplateActivateIn,
    TemplateCatalogueOut,
    TemplateCatalogueVariableOut,
    TemplateDraftIn,
    TemplateEditIn,
    TemplateReviewIn,
    TemplateVariableOut,
    TemplateVersionOut,
)
from mmpms.auth import StaffPrincipal
from mmpms.errors import BadRequest
from mmpms.models import MessageTemplate, StaffUser
from mmpms.roles import APPROVE_TEMPLATES, MANAGE_TEMPLATES, VIEW_TEMPLATES
from mmpms.services import template_admin
from mmpms.services.templates import (
    CONTEXTS,
    MAX_BODY,
    NOT_SENT_BY_HAND,
    SEND_ROLES,
    SYSTEM_TEMPLATES,
    VARIABLES,
    provider_text,
)

router = APIRouter(prefix="/api/message-templates", tags=["message templates"])


def _name(db: Session, staff_id: uuid.UUID | None) -> str | None:
    member = db.get(StaffUser, staff_id) if staff_id else None
    return member.full_name if member else None


def _out(db: Session, t: MessageTemplate) -> TemplateVersionOut:
    return TemplateVersionOut(
        id=t.id, key=t.key, channel=t.channel, language=t.language, version=t.version, status=t.status,
        description=t.description, body=t.body, provider_text=provider_text(t.channel, t.body),
        variables=[TemplateVariableOut(name=v["name"], type=v.get("type", "text"), max_len=int(v.get("max_len", 40)))
                   for v in t.variables],
        buttons=[b.get("text", b.get("payload", "")) for b in t.buttons], purpose=t.purpose, category=t.category,
        send_roles=list(t.send_roles), is_system=t.key in SYSTEM_TEMPLATES,
        provider_template_id=t.provider_template_id, drafted_by=_name(db, t.drafted_by_staff_id),
        submitted_at=t.submitted_at, reviewed_by=_name(db, t.reviewed_by_staff_id), reviewed_at=t.reviewed_at,
        review_note=t.review_note, activated_at=t.activated_at, retired_at=t.retired_at, created_at=t.created_at,
    )


@router.get("", response_model=list[TemplateVersionOut])
def list_versions(_: StaffPrincipal = Depends(staff_with(VIEW_TEMPLATES)),
                  db: Session = DbSession) -> list[TemplateVersionOut]:
    rows = db.scalars(select(MessageTemplate).order_by(MessageTemplate.key, MessageTemplate.channel,
                                                       MessageTemplate.language, MessageTemplate.version.desc()))
    return [_out(db, t) for t in rows]


@router.get("/catalogue", response_model=TemplateCatalogueOut)
def catalogue(_: StaffPrincipal = Depends(staff_with(VIEW_TEMPLATES))) -> TemplateCatalogueOut:
    return TemplateCatalogueOut(
        variables=[TemplateCatalogueVariableOut(name=n, type=t, max_len=m, description=d)
                   for n, (t, m, d) in VARIABLES.items()],
        contexts={k: list(v) for k, v in CONTEXTS.items()},
        system_templates={k: {"context": c, "purpose": p} for k, (c, p) in SYSTEM_TEMPLATES.items()},
        not_sent_by_hand=sorted(NOT_SENT_BY_HAND), send_roles=list(SEND_ROLES), max_body=MAX_BODY,
    )


@router.post("", response_model=TemplateVersionOut, status_code=201)
def draft(body: TemplateDraftIn, principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
          db: Session = DbSession) -> TemplateVersionOut:
    template = template_admin.draft(db, principal, key=body.key, channel=body.channel, language=body.language,
                                    body=body.body, purpose=body.purpose, send_roles=list(body.send_roles),
                                    description=body.description)
    return _out(db, template)


@router.put("/{template_id}", response_model=TemplateVersionOut)
def edit(template_id: uuid.UUID, body: TemplateEditIn,
         principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
         db: Session = DbSession) -> TemplateVersionOut:
    template = template_admin.edit(db, principal, template_id, body=body.body, purpose=body.purpose,
                                   send_roles=list(body.send_roles), description=body.description)
    return _out(db, template)


@router.post("/{template_id}/submit", response_model=TemplateVersionOut)
def submit(template_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
           db: Session = DbSession) -> TemplateVersionOut:
    return _out(db, template_admin.submit(db, principal, template_id))


@router.post("/{template_id}/review", response_model=TemplateVersionOut)
def review(template_id: uuid.UUID, body: TemplateReviewIn,
           principal: StaffPrincipal = Depends(staff_with(APPROVE_TEMPLATES)),
           db: Session = DbSession) -> TemplateVersionOut:
    if body.approve and not body.checked_for_health_information:
        raise BadRequest("confirm you checked the wording for health information before approving")
    return _out(db, template_admin.review(db, principal, template_id, approve=body.approve, note=body.note))


@router.post("/{template_id}/activate", response_model=TemplateVersionOut)
def activate(template_id: uuid.UUID, body: TemplateActivateIn,
             principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
             db: Session = DbSession) -> TemplateVersionOut:
    return _out(db, template_admin.activate(db, principal, template_id, body.provider_template_id))


@router.post("/{template_id}/discard", response_model=TemplateVersionOut)
def discard(template_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
            db: Session = DbSession) -> TemplateVersionOut:
    return _out(db, template_admin.discard(db, principal, template_id))


@router.post("/{template_id}/retire", response_model=TemplateVersionOut)
def retire(template_id: uuid.UUID, principal: StaffPrincipal = Depends(staff_with(MANAGE_TEMPLATES)),
           db: Session = DbSession) -> TemplateVersionOut:
    return _out(db, template_admin.retire(db, principal, template_id))
