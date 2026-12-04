"""WhatsApp Cloud API (Meta) adapter.

Most Indian BSPs either expose this API directly or a close variant. If the chosen BSP uses its
own format, add an adapter beside this one that implements the same WhatsAppProvider interface.
"""

import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

import httpx

from mmpms.providers.base import InboundEvent, ProviderError, ProviderEvent, SendResult, StatusEvent

# Cloud API error codes meaning the number can't receive WhatsApp messages.
UNREACHABLE_CODES = {"131026", "131021"}


class MetaWhatsApp:
    name = "meta-whatsapp"

    def __init__(self, phone_number_id: str, access_token: str, app_secret: str, graph_version: str) -> None:
        self._url = f"https://graph.facebook.com/{graph_version}/{phone_number_id}/messages"
        self._token = access_token
        self._app_secret = app_secret
        self._http = httpx.Client(timeout=10.0)

    def _post(self, body: dict[str, Any]) -> SendResult:
        response = self._http.post(self._url, json=body, headers={"Authorization": f"Bearer {self._token}"})
        data = response.json() if response.content else {}
        if response.status_code >= 400:
            error = data.get("error", {})
            code = str(error.get("code", response.status_code))
            raise ProviderError(error.get("message", "WhatsApp send failed"), code=code,
                                unreachable=code in UNREACHABLE_CODES)
        return SendResult(data["messages"][0]["id"])

    def send_template(
        self, to: str, template_name: str, language: str, variables: list[str], button_payloads: list[str]
    ) -> SendResult:
        components: list[dict[str, Any]] = [
            {"type": "body", "parameters": [{"type": "text", "text": v} for v in variables]}
        ]
        for index, payload in enumerate(button_payloads):
            components.append({
                "type": "button", "sub_type": "quick_reply", "index": str(index),
                "parameters": [{"type": "payload", "payload": payload}],
            })
        return self._post({
            "messaging_product": "whatsapp",
            "to": to.lstrip("+"),
            "type": "template",
            "template": {"name": template_name, "language": {"code": language}, "components": components},
        })

    def send_text(self, to: str, text: str) -> SendResult:
        return self._post({"messaging_product": "whatsapp", "to": to.lstrip("+"), "type": "text",
                           "text": {"body": text}})

    def verify_signature(self, body: bytes, headers: Mapping[str, str]) -> bool:
        given = headers.get("x-hub-signature-256") or headers.get("X-Hub-Signature-256") or ""
        expected = "sha256=" + hmac.new(self._app_secret.encode(), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(given, expected)

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]:
        events: list[ProviderEvent] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for st in value.get("statuses", []):
                    errors = st.get("errors") or [{}]
                    events.append(StatusEvent(
                        event_key=f"status:{st['id']}:{st['status']}",
                        provider_message_id=st["id"],
                        status=st["status"],
                        error_code=str(errors[0].get("code")) if errors[0] else None,
                    ))
                for msg in value.get("messages", []):
                    text = None
                    payload_value = None
                    if msg.get("type") == "text":
                        text = msg.get("text", {}).get("body")
                    elif msg.get("type") == "button":
                        payload_value = msg.get("button", {}).get("payload")
                        text = msg.get("button", {}).get("text")
                    elif msg.get("type") == "interactive":
                        reply = msg.get("interactive", {}).get("button_reply", {})
                        payload_value, text = reply.get("id"), reply.get("title")
                    events.append(InboundEvent(
                        event_key=f"msg:{msg['id']}",
                        provider_message_id=msg["id"],
                        from_phone="+" + msg["from"].lstrip("+"),
                        text=text,
                        button_payload=payload_value,
                        context_message_id=(msg.get("context") or {}).get("id"),
                        extra={"type": msg.get("type")},
                    ))
        return events
