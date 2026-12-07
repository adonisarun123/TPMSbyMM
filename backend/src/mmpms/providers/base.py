"""Provider interfaces. The rest of the platform only talks to these, never to a vendor API directly."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class SendResult:
    provider_message_id: str


class ProviderError(Exception):
    """A send failed. `unreachable` means the number can't get messages on this channel at all."""

    def __init__(self, message: str, code: str = "error", unreachable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.unreachable = unreachable


@dataclass(frozen=True)
class StatusEvent:
    event_key: str
    provider_message_id: str
    status: str  # sent | delivered | read | failed | undelivered
    error_code: str | None = None


@dataclass(frozen=True)
class InboundEvent:
    event_key: str
    provider_message_id: str
    from_phone: str  # E.164
    text: str | None = None
    button_payload: str | None = None
    context_message_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


ProviderEvent = StatusEvent | InboundEvent


class WhatsAppProvider(Protocol):
    name: str

    def send_template(
        self, to: str, template_name: str, language: str, variables: list[str], button_payloads: list[str]
    ) -> SendResult: ...

    def send_text(self, to: str, text: str) -> SendResult: ...

    def verify_signature(self, body: bytes, headers: Mapping[str, str]) -> bool: ...

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]: ...


class SmsProvider(Protocol):
    name: str

    # urgent: a sign-in code, which the gateway may send ahead of other messages.
    def send(self, to: str, dlt_template_id: str, text: str, urgent: bool = False) -> SendResult: ...

    # query: the webhook URL's query string, for gateways that authenticate with a token there.
    def verify_signature(self, body: bytes, headers: Mapping[str, str],
                         query: Mapping[str, str] | None = None) -> bool: ...

    def parse_webhook(self, payload: dict[str, Any]) -> list[ProviderEvent]: ...
