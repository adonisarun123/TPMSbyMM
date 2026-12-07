"""Local stand-ins for WhatsApp and SMS. They record what was sent and accept simulated webhooks.

Simulated webhooks use a simple JSON shape, signed with HMAC-SHA256 in the X-Mock-Signature header:
    {"events": [
        {"type": "status", "id": "evt-1", "message_id": "mock-wa-...", "status": "delivered"},
        {"type": "inbound", "id": "evt-2", "message_id": "in-1", "from": "+919876543210",
         "text": "STOP", "button_payload": null, "context_message_id": "mock-wa-..."}
    ]}
Numbers ending in 0000 are treated as not on WhatsApp, to exercise the SMS fallback.
"""

import hashlib
import hmac
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from mmpms.providers.base import InboundEvent, ProviderError, ProviderEvent, SendResult, StatusEvent

UNREACHABLE_SUFFIX = "0000"
log = logging.getLogger("mmpms.mock_provider")


@dataclass
class SentRecord:
    provider_message_id: str
    to: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _verify(secret: str, body: bytes, headers: Mapping[str, str]) -> bool:
    given = headers.get("x-mock-signature") or headers.get("X-Mock-Signature") or ""
    return hmac.compare_digest(given, sign(secret, body))


def _parse(payload: dict[str, Any]) -> list[ProviderEvent]:
    events: list[ProviderEvent] = []
    for item in payload.get("events", []):
        if item.get("type") == "status":
            events.append(
                StatusEvent(
                    event_key=str(item["id"]),
                    provider_message_id=str(item["message_id"]),
                    status=str(item["status"]),
                    error_code=item.get("error_code"),
                )
            )
        elif item.get("type") == "inbound":
            events.append(
                InboundEvent(
                    event_key=str(item["id"]),
                    provider_message_id=str(item.get("message_id") or item["id"]),
                    from_phone=str(item["from"]),
                    text=item.get("text"),
                    button_payload=item.get("button_payload"),
                    context_message_id=item.get("context_message_id"),
                )
            )
    return events


class MockWhatsApp:
    name = "mock-whatsapp"

    def __init__(self, webhook_secret: str) -> None:
        self.secret = webhook_secret
        self.sent: list[SentRecord] = []

    def send_template(
        self, to: str, template_name: str, language: str, variables: list[str], button_payloads: list[str]
    ) -> SendResult:
        if to.endswith(UNREACHABLE_SUFFIX):
            raise ProviderError("number is not on WhatsApp", code="not_on_whatsapp", unreachable=True)
        record = SentRecord(
            f"mock-wa-{uuid.uuid4()}", to, "template",
            {"template": template_name, "language": language, "variables": variables, "buttons": button_payloads},
        )
        self.sent.append(record)
        log.info("MOCK WhatsApp template %s to %s: %s", template_name, to[-4:], variables)
        return SendResult(record.provider_message_id)

    def send_text(self, to: str, text: str) -> SendResult:
        record = SentRecord(f"mock-wa-{uuid.uuid4()}", to, "text", {"text": text})
        self.sent.append(record)
        log.info("MOCK WhatsApp text to %s: %s", to[-4:], text)
        return SendResult(record.provider_message_id)

    def verify_signature(self, body: bytes, headers: Mapping[str, str]) -> bool:
        return _verify(self.secret, body, headers)

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]:
        return _parse(payload)


class MockSms:
    name = "mock-sms"

    def __init__(self, webhook_secret: str) -> None:
        self.secret = webhook_secret
        self.sent: list[SentRecord] = []

    def send(self, to: str, dlt_template_id: str, text: str, urgent: bool = False) -> SendResult:
        record = SentRecord(f"mock-sms-{uuid.uuid4()}", to, "sms",
                            {"dlt_template_id": dlt_template_id, "text": text, "urgent": urgent})
        self.sent.append(record)
        log.info("MOCK SMS %s to %s", dlt_template_id, to[-4:])
        return SendResult(record.provider_message_id)

    def verify_signature(self, body: bytes, headers: Mapping[str, str],
                         query: Mapping[str, str] | None = None) -> bool:
        return _verify(self.secret, body, headers)

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]:
        return _parse(payload)
