"""Storage limitation (DPDP Act, s. 8(7)): personal data kept only as long as its purpose needs.

Run once a day by the worker. What it removes, and why it's safe to:
  - sign-in code records (phone number, IP address) after MMPMS_OTP_RETENTION_DAYS: rate limiting
    looks back 24 hours, and the audit log keeps a masked record of every code;
  - raw provider webhooks (phone numbers, the text patients send) after MMPMS_WEBHOOK_RETENTION_DAYS,
    once handled or given up: what the hospital needs is already in messages and calls, and
    providers retry within hours, so deduplication needs no more;
  - call recordings after MMPMS_RECORDING_RETENTION_DAYS: S3 deletes the audio (a lifecycle rule
    on the same number of days, in Mumbai and in the Hyderabad copy); this marks the calls
    "expired", so nobody is offered a recording that is gone.
Kept: patient records, appointments, messages, consent history and the audit log, which the
hospital must keep (see docs/runbooks/data-requests.md). Each run is in the audit log, with counts.
"""

import logging
from datetime import timedelta

from sqlalchemy import delete, or_, update
from sqlalchemy.orm import Session

from mmpms import audit, timeutil
from mmpms.audit import SYSTEM
from mmpms.config import get_settings
from mmpms.models import Call, OtpChallenge, WebhookEvent
from mmpms.services.messaging import MAX_EVENT_ATTEMPTS

log = logging.getLogger(__name__)


def run(session: Session) -> dict[str, int]:
    settings = get_settings()
    now = timeutil.now()
    codes = session.execute(delete(OtpChallenge).where(
        OtpChallenge.created_at < now - timedelta(days=settings.otp_retention_days))).rowcount
    webhooks = session.execute(delete(WebhookEvent).where(
        WebhookEvent.received_at < now - timedelta(days=settings.webhook_retention_days),
        or_(WebhookEvent.processed_at.is_not(None), WebhookEvent.attempts >= MAX_EVENT_ATTEMPTS))).rowcount
    recordings = session.execute(update(Call).where(
        Call.recording_status == "stored",
        Call.started_at < now - timedelta(days=settings.recording_retention_days),
    ).values(recording_status="expired", recording_key=None)).rowcount
    counts = {"sign_in_codes": codes or 0, "webhook_events": webhooks or 0, "recordings": recordings or 0}
    audit.record(session, SYSTEM, "retention.run", details={
        **counts, "days": {"sign_in_codes": settings.otp_retention_days,
                           "webhook_events": settings.webhook_retention_days,
                           "recordings": settings.recording_retention_days}})
    log.info("retention: removed %s sign-in codes and %s webhook events; %s recordings expired",
             counts["sign_in_codes"], counts["webhook_events"], counts["recordings"])
    return counts
