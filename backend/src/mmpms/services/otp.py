"""One-time codes that prove a patient holds a phone number before booking or managing bookings."""

import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import Actor
from mmpms.config import get_settings
from mmpms.errors import BadRequest, NotFound, RateLimited
from mmpms.models import OtpChallenge
from mmpms.phone import is_indian_mobile, mask_phone
from mmpms.providers import ProviderError, get_sms
from mmpms.services.templates import find_template, render

log = logging.getLogger(__name__)

IP_LIMIT_PER_10_MIN = 10


@dataclass(frozen=True)
class VerifyResult:
    phone: str | None
    error: str | None
    purpose: str | None = None


def _hash(challenge_id: uuid.UUID, code: str) -> str:
    key = get_settings().app_secret.encode()
    return hmac.new(key, f"{challenge_id}:{code}".encode(), hashlib.sha256).hexdigest()


def request_code(session: Session, phone: str, purpose: str, ip: str | None, language: str = "en") -> tuple[
        OtpChallenge, str | None]:
    """A new code, sent by SMS. Returns the code, or None if the SMS gateway refused or timed out.

    A failed send still keeps its (unusable) challenge, so it counts against the number's and the
    address's limits: a send that timed out may still have reached the phone, and a slow gateway
    must not let anyone send codes without limit. The caller commits, then reports the failure.
    """
    settings = get_settings()
    now = timeutil.now()
    window_start = now - timedelta(minutes=10)
    if not is_indian_mobile(phone):
        raise BadRequest("codes can only be sent to an Indian mobile number")

    per_phone = session.scalar(select(func.count()).select_from(OtpChallenge).where(
        OtpChallenge.phone == phone, OtpChallenge.created_at > window_start))
    if per_phone >= settings.otp_max_requests_per_10_min:
        raise RateLimited("too many codes requested for this number; try again in 10 minutes")
    today = session.scalar(select(func.count()).select_from(OtpChallenge).where(
        OtpChallenge.phone == phone, OtpChallenge.created_at > now - timedelta(days=1)))
    if today >= settings.otp_max_requests_per_day:
        # CloudWatch alarms on this phrase: someone may be guessing codes for this phone.
        log.warning("OTP_DAILY_LIMIT phone=%s", mask_phone(phone))
        raise RateLimited("too many codes requested for this number in the last 24 hours; try again later or "
                          "call the hospital")
    if ip:
        per_ip = session.scalar(select(func.count()).select_from(OtpChallenge).where(
            OtpChallenge.request_ip == ip, OtpChallenge.created_at > window_start))
        if per_ip >= IP_LIMIT_PER_10_MIN:
            raise RateLimited("too many codes requested; try again in 10 minutes")

    code = f"{secrets.randbelow(10**6):06d}"
    challenge = OtpChallenge(id=uuid.uuid4(), phone=phone, purpose=purpose, attempts=0, request_ip=ip,
                             expires_at=now + timedelta(minutes=settings.otp_ttl_minutes), created_at=now)
    challenge.code_hash = _hash(challenge.id, code)
    session.add(challenge)
    session.flush()

    template = find_template(session, "otp", "sms", language)
    rendered = render(template, {"code": code, "hospital_name": settings.hospital_name,
                                 "minutes": str(settings.otp_ttl_minutes)})
    try:
        get_sms().send(phone, template.provider_template_id, rendered.text, urgent=True)
    except ProviderError as exc:
        log.warning("sign-in code not sent to %s (%s)", mask_phone(phone), exc.code)
        challenge.expires_at = now  # can't be used, but still counts
        audit.record(session, Actor("patient", None), "otp.send_failed", entity_type="otp_challenge",
                     entity_id=challenge.id, details={"phone": mask_phone(phone), "error": exc.code})
        return challenge, None
    audit.record(session, Actor("patient", None), "otp.requested", entity_type="otp_challenge",
                 entity_id=challenge.id, details={"phone": mask_phone(phone), "purpose": purpose})
    return challenge, code


def verify_code(session: Session, challenge_id: uuid.UUID, code: str) -> VerifyResult:
    """Never raises for a wrong code, so the caller can commit the attempt count first."""
    challenge = session.get(OtpChallenge, challenge_id, with_for_update=True)
    if challenge is None:
        raise NotFound("this code request was not found; ask for a new code")
    settings = get_settings()
    if challenge.consumed_at is not None:
        return VerifyResult(None, "this code has already been used; ask for a new code")
    if challenge.expires_at <= timeutil.now():
        return VerifyResult(None, "this code has expired; ask for a new code")
    if challenge.attempts >= settings.otp_max_attempts:
        return VerifyResult(None, "too many wrong attempts; ask for a new code")

    challenge.attempts += 1
    if not hmac.compare_digest(challenge.code_hash, _hash(challenge.id, code.strip())):
        left = settings.otp_max_attempts - challenge.attempts
        return VerifyResult(None, f"that code is not right; {left} attempts left" if left else
                            "too many wrong attempts; ask for a new code")

    challenge.consumed_at = timeutil.now()
    audit.record(session, Actor("patient", None), "otp.verified", entity_type="otp_challenge",
                 entity_id=challenge.id, details={"phone": mask_phone(challenge.phone)})
    return VerifyResult(challenge.phone, None, challenge.purpose)
