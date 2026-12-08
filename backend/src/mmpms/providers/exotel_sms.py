"""SMS through Exotel, the hospital's telephony provider, on DLT-registered templates.

Sending: POST /v1/Accounts/<sid>/Sms/send.json with the DLT header (sender ID), the entity ID and
the template's DLT ID; the reply names the message's Sid. Exotel then reports delivery to
StatusCallback (/webhooks/sms?token=<MMPMS_SMS_WEBHOOK_SECRET>) as a form POST with SmsSid, Status
and DetailedStatus. Exotel doesn't sign these, so the token in the URL is the check, as for calls.

Statuses: queued, sending, submitted and sent are on the way ("sent" is left as it is: Exotel's
documentation is unclear whether it means delivered, and reading it as delivered would hide a later
failure, which puts the patient on the call list). "delivered" is delivered; failed, failed-dnd and
expired are failures. Confirm the statuses with a test SMS before go-live.
"""

import hmac
import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from mmpms.providers.base import ProviderError, ProviderEvent, SendResult, StatusEvent

log = logging.getLogger(__name__)

_DIGIT_RUN = re.compile(r"\d{5,}")


def _mask_digits(text: str) -> str:
    return _DIGIT_RUN.sub(lambda m: "•" * (len(m.group()) - 4) + m.group()[-4:], text)


EXOTEL_SMS_STATUS = {"delivered": "delivered", "failed": "failed", "failed-dnd": "failed", "failed_dnd": "failed",
                     "expired": "undelivered"}


class ExotelSms:
    name = "exotel-sms"

    def __init__(self, sid: str, api_key: str, api_token: str, subdomain: str, sender: str, dlt_entity_id: str,
                 webhook_token: str, public_api_url: str) -> None:
        self._url = f"https://{subdomain}/v1/Accounts/{sid}/Sms/send.json"
        self._auth = (api_key, api_token)
        self._sender = sender
        self._entity = dlt_entity_id
        self._webhook_token = webhook_token
        self._callback = f"{public_api_url.rstrip('/')}/webhooks/sms?token={quote(webhook_token, safe='')}"
        self._http = httpx.Client(timeout=15.0, follow_redirects=False)

    def send(self, to: str, dlt_template_id: str, text: str, urgent: bool = False) -> SendResult:
        data = {"From": self._sender, "To": to, "Body": text, "DltEntityId": self._entity,
                "DltTemplateId": dlt_template_id, "StatusCallback": self._callback}
        if urgent:
            data["Priority"] = "high"  # Exotel asks that this be kept for codes like OTPs
        try:
            response = self._http.post(self._url, auth=self._auth, data=data)
        except httpx.HTTPError as exc:
            raise ProviderError("Exotel couldn't be reached", code="exotel_unreachable") from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        message = payload.get("SMSMessage") if isinstance(payload, dict) else None
        if response.status_code >= 400 or not isinstance(message, dict) or not message.get("Sid"):
            error = payload.get("RestException") if isinstance(payload, dict) else None
            reason = error.get("Message") if isinstance(error, dict) else None
            # The text and the number are never logged: Exotel's reason can quote the number, so any run of
            # digits in it is masked like a phone number (last four shown).
            log.warning("Exotel refused an SMS on template %s (%s): %s", dlt_template_id, response.status_code,
                        _mask_digits(str(reason))[:200] if reason else "no reason given")
            status = response.status_code
            raise ProviderError(f"Exotel refused the SMS ({status})", code=f"exotel_{status}")
        return SendResult(str(message["Sid"]))

    def verify_signature(self, body: bytes, headers: Mapping[str, str], query: Mapping[str, str] | None = None) -> bool:
        given = (query or {}).get("token")
        return bool(given) and hmac.compare_digest(self._webhook_token, given or "")

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]:
        sid = str(payload.get("SmsSid") or "")
        raw = str(payload.get("Status") or "").lower()
        status = EXOTEL_SMS_STATUS.get(raw)
        if not sid or status is None:  # on the way, or not a delivery report
            return []
        detail = payload.get("DetailedStatus") or ("FAILED_DND" if "dnd" in raw else raw.upper())
        return [StatusEvent(event_key=f"exotel-sms:{sid}:{raw}", provider_message_id=sid, status=status,
                            error_code=None if status == "delivered" else str(detail)[:60])]
