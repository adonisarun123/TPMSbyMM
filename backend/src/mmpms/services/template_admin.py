"""Template maker-checker.

An ADMIN drafts a version of a template (its wording, the consent it needs and who may send it).
An AUDITOR reads it and approves it or sends it back with a note. The ADMIN then registers the
approved wording with Meta (WhatsApp) or on DLT (SMS), outside this system, and turns it on with
the reference the provider issued. Turning a version on retires the version it replaces, in the
same transaction, so there is never a moment with none.

Once a version leaves draft its wording and settings are fixed; the database refuses changes
(migration 0007), so what was approved is exactly what is sent. Every step is in the audit log.
"""

import re
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.auth import StaffPrincipal
from mmpms.errors import BadRequest, Conflict, Forbidden, NotFound
from mmpms.models import MessageTemplate
from mmpms.services.templates import (
    CONTEXTS,
    DRAFT_PURPOSES,
    NOT_SENT_BY_HAND,
    SEND_ROLES,
    SYSTEM_TEMPLATES,
    check_body,
    variables_for,
)

KEY = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
PROVIDER_ID = {
    "whatsapp": re.compile(r"^[a-z0-9_]{1,512}$"),  # the template name approved by Meta
    "sms": re.compile(r"^[0-9]{10,25}$"),  # the DLT template ID
}
IN_PROGRESS = ("draft", "in_review", "approved")


def _get(session: Session, template_id: uuid.UUID, *, lock: bool = True) -> MessageTemplate:
    template = session.get(MessageTemplate, template_id, with_for_update=lock)
    if template is None:
        raise NotFound("template not found")
    return template


def _settings(session: Session, key: str, channel: str, body: str, purpose: str | None,
              send_roles: list[str]) -> tuple[list[dict[str, object]], str, list[str]]:
    """Check a draft's wording and settings. Returns its variables, purpose and send roles."""
    check_body(session, channel, body)
    context, fixed_purpose = SYSTEM_TEMPLATES.get(key, ("appointment", None))
    if fixed_purpose is None:
        if purpose not in DRAFT_PURPOSES:
            raise BadRequest("choose what the message is for: appointment service or follow-up care")
        fixed_purpose = purpose
    roles = sorted(set(send_roles))
    if any(r not in SEND_ROLES for r in roles):
        raise BadRequest("only supervisors, agents, front desk and doctors can send messages by hand")
    if key in NOT_SENT_BY_HAND and roles:
        raise BadRequest("this message is only sent by the system, so no one can send it by hand")
    return variables_for(body.strip(), CONTEXTS[context]), fixed_purpose, roles


def draft(session: Session, principal: StaffPrincipal, *, key: str, channel: str, language: str, body: str,
          purpose: str | None, send_roles: list[str], description: str | None) -> MessageTemplate:
    if not KEY.match(key):
        raise BadRequest("the key is 3-40 lowercase letters, digits and underscores, starting with a letter")
    if channel not in ("whatsapp", "sms") or language not in ("en", "hi"):
        raise BadRequest("unknown channel or language")
    variables, purpose, roles = _settings(session, key, channel, body, purpose, send_roles)
    versions = session.scalars(select(MessageTemplate).where(
        MessageTemplate.key == key, MessageTemplate.channel == channel, MessageTemplate.language == language)
        .order_by(MessageTemplate.version.desc()).with_for_update()).all()
    if any(v.status in IN_PROGRESS for v in versions):
        raise Conflict("a version of this template is already being worked on; finish or discard it first",
                       code="draft_exists")
    # The same wording again is allowed: that is how a template is re-registered, for example to
    # swap a placeholder DLT ID for the real one; it still goes through review.
    latest = versions[0] if versions else None
    template = MessageTemplate(
        key=key, channel=channel, language=language, version=(latest.version + 1) if latest else 1,
        status="draft", body=body.strip(), variables=variables,
        # Quick-reply buttons (Confirm / Reschedule) carry over: the reply handling depends on them.
        buttons=latest.buttons if latest else [], purpose=purpose,
        category="authentication" if key == "otp" else "utility", send_roles=roles,
        description=(description or "").strip() or (latest.description if latest else None),
        drafted_by_staff_id=principal.id,
    )
    try:
        # The lock above only covers versions that exist: two first drafts of a new template at
        # once both get here, and the database lets only one through.
        with session.begin_nested():
            session.add(template)
            session.flush()
    except IntegrityError:
        raise Conflict("a version of this template is already being worked on; finish or discard it first",
                       code="draft_exists") from None
    audit.record(session, Actor.staff(principal.id), "template.drafted", entity_type="message_template",
                 entity_id=template.id, details={"key": key, "channel": channel, "language": language,
                                                 "version": template.version})
    return template


def edit(session: Session, principal: StaffPrincipal, template_id: uuid.UUID, *, body: str, purpose: str | None,
         send_roles: list[str], description: str | None) -> MessageTemplate:
    template = _get(session, template_id)
    if template.status != "draft":
        raise Conflict("only a draft can be changed", code="not_draft")
    template.variables, template.purpose, template.send_roles = _settings(
        session, template.key, template.channel, body, purpose, send_roles)
    template.body = body.strip()
    template.description = (description or "").strip() or None
    template.drafted_by_staff_id = principal.id  # whoever last wrote it is the maker
    audit.record(session, Actor.staff(principal.id), "template.edited", entity_type="message_template",
                 entity_id=template.id, details={"key": template.key, "version": template.version})
    return template


def submit(session: Session, principal: StaffPrincipal, template_id: uuid.UUID) -> MessageTemplate:
    template = _get(session, template_id)
    if template.status != "draft":
        raise Conflict("only a draft can be sent for review", code="not_draft")
    template.status, template.submitted_at = "in_review", timeutil.now()
    # A fresh submission gets a fresh review. An earlier send-back's note stays in the audit log.
    template.reviewed_by_staff_id = template.reviewed_at = template.review_note = None
    audit.record(session, Actor.staff(principal.id), "template.submitted", entity_type="message_template",
                 entity_id=template.id, details={"key": template.key, "version": template.version})
    return template


def review(session: Session, principal: StaffPrincipal, template_id: uuid.UUID, *, approve: bool,
           note: str | None) -> MessageTemplate:
    template = _get(session, template_id)
    if template.status != "in_review":
        raise Conflict("this version is not waiting for review", code="not_in_review")
    if template.drafted_by_staff_id == principal.id:
        raise Forbidden("you can't review a template you wrote")
    note = (note or "").strip() or None
    if not approve and (note is None or len(note) < 5):
        raise BadRequest("say what needs to change, so the author can fix it")
    template.reviewed_by_staff_id, template.reviewed_at, template.review_note = principal.id, timeutil.now(), note
    # Sent back: it becomes a draft again, with the note, for the author to change and resubmit.
    template.status = "approved" if approve else "draft"
    audit.record(session, Actor.staff(principal.id), "template.approved" if approve else "template.returned",
                 entity_type="message_template", entity_id=template.id,
                 details={"key": template.key, "version": template.version, "channel": template.channel,
                          "language": template.language, "note": note})
    return template


def activate(session: Session, principal: StaffPrincipal, template_id: uuid.UUID,
             provider_template_id: str) -> MessageTemplate:
    template = _get(session, template_id)
    if template.status != "approved":
        raise Conflict("only an approved version can be turned on", code="not_approved")
    provider_template_id = provider_template_id.strip()
    if not PROVIDER_ID[template.channel].match(provider_template_id):
        raise BadRequest("enter the template name Meta approved (lowercase letters, digits, underscores)"
                         if template.channel == "whatsapp" else "enter the DLT template ID (digits only)")
    now = timeutil.now()
    current = session.scalars(select(MessageTemplate).where(
        MessageTemplate.key == template.key, MessageTemplate.channel == template.channel,
        MessageTemplate.language == template.language, MessageTemplate.status == "active").with_for_update()).first()
    if current is not None:
        current.status, current.retired_at = "retired", now
        session.flush()  # the old version stops before the new one starts: only one is ever active
    template.status, template.activated_at, template.provider_template_id = "active", now, provider_template_id
    session.flush()
    audit.record(session, Actor.staff(principal.id), "template.activated", entity_type="message_template",
                 entity_id=template.id, details={"key": template.key, "version": template.version,
                                                 "channel": template.channel, "language": template.language,
                                                 "replaces_version": current.version if current else None})
    return template


def discard(session: Session, principal: StaffPrincipal, template_id: uuid.UUID) -> MessageTemplate:
    """Drop a version that won't be used, for example one Meta or DLT rejected."""
    template = _get(session, template_id)
    if template.status not in IN_PROGRESS:
        raise Conflict("only a version that isn't in use can be discarded", code="not_in_progress")
    template.status = "discarded"
    audit.record(session, Actor.staff(principal.id), "template.discarded", entity_type="message_template",
                 entity_id=template.id, details={"key": template.key, "version": template.version})
    return template


def retire(session: Session, principal: StaffPrincipal, template_id: uuid.UUID) -> MessageTemplate:
    template = _get(session, template_id)
    if template.status != "active":
        raise Conflict("only a template in use can be retired", code="not_active")
    if template.key in SYSTEM_TEMPLATES:
        raise Conflict("the system needs this template; approve a new version to replace it instead",
                       code="system_template")
    template.status, template.retired_at = "retired", timeutil.now()
    audit.record(session, Actor.staff(principal.id), "template.retired", entity_type="message_template",
                 entity_id=template.id, details={"key": template.key, "version": template.version})
    return template
