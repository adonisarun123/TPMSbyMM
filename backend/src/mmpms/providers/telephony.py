"""Telephony providers: a mock for local work and an Exotel adapter.

The platform only sees normalised CallEvents:
  incoming      a patient's call reached the IVR (Exotel's pre-call webhook)
  answered      an agent picked up; drives the screen pop
  completed     the call ended; may carry a recording URL
  agent_missed  a call was offered to an agent who didn't answer
  keypress      the patient pressed a key in a reminder call (step says which menu)

The emergency option (key 9) is configured inside the Exotel flow and never depends on this code.
"""

import hmac
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallEvent:
    event_key: str
    kind: str  # incoming | answered | completed | agent_missed
    provider_call_id: str
    direction: str | None = None
    from_phone: str | None = None
    to_phone: str | None = None
    agent_phone: str | None = None
    status: str | None = None  # completed | no_answer | busy | failed | cancelled
    duration_seconds: int | None = None
    recording_url: str | None = None
    ivr_choice: str | None = None
    step: str | None = None  # keypress only: "menu" or "confirm_cancel"


class TelephonyError(Exception):
    pass


class TelephonyProvider(Protocol):
    name: str

    def connect_call(self, agent_phone: str, patient_phone: str, status_callback_url: str) -> str: ...

    def start_reminder_call(self, patient_phone: str, status_callback_url: str) -> str: ...

    def set_agent_available(self, agent_id: str, available: bool) -> None: ...

    def download_recording(self, url: str, max_bytes: int) -> bytes: ...

    def delete_recording(self, provider_call_id: str) -> bool: ...

    def verify(self, token: str | None, headers: Mapping[str, str]) -> bool: ...

    def parse(self, stage: str, params: Mapping[str, Any]) -> list[CallEvent]: ...


def _token_ok(expected: str, given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(expected, given or "")


# ------------------------------------------------------------------ mock
@dataclass
class MockTelephony:
    """Records what the platform asked for. Webhooks use this JSON shape:
    {"events": [{"id": "e1", "kind": "incoming", "call_id": "c1", "from": "+91...", "to": "+91...",
                 "agent_phone": null, "status": null, "duration": null, "recording_url": null, "ivr": "1"}]}
    """

    webhook_token: str
    name: str = "mock-telephony"
    connected: list[dict[str, str]] = field(default_factory=list)
    availability: dict[str, bool] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)
    reminder_calls: list[dict[str, str]] = field(default_factory=list)
    fail_downloads: bool = False

    def connect_call(self, agent_phone: str, patient_phone: str, status_callback_url: str) -> str:
        call_id = f"mock-call-{uuid.uuid4()}"
        self.connected.append({"call_id": call_id, "agent": agent_phone, "patient": patient_phone,
                               "callback": status_callback_url})
        log.info("MOCK call: ringing agent %s first, then patient %s", agent_phone[-4:], patient_phone[-4:])
        return call_id

    def start_reminder_call(self, patient_phone: str, status_callback_url: str) -> str:
        call_id = f"mock-reminder-{uuid.uuid4()}"
        self.reminder_calls.append({"call_id": call_id, "patient": patient_phone, "callback": status_callback_url})
        log.info("MOCK reminder call to %s", patient_phone[-4:])
        return call_id

    def set_agent_available(self, agent_id: str, available: bool) -> None:
        self.availability[agent_id] = available
        log.info("MOCK agent %s is now %s", agent_id, "available" if available else "unavailable")

    def download_recording(self, url: str, max_bytes: int) -> bytes:
        if self.fail_downloads:
            raise TelephonyError("recording download failed")
        return b"ID3MOCK-AUDIO:" + url.encode()

    def delete_recording(self, provider_call_id: str) -> bool:
        self.deleted.append(provider_call_id)
        return True

    def verify(self, token: str | None, headers: Mapping[str, str]) -> bool:
        return _token_ok(self.webhook_token, token)

    def parse(self, stage: str, params: Mapping[str, Any]) -> list[CallEvent]:
        return [CallEvent(
            event_key=str(e["id"]), kind=str(e["kind"]), provider_call_id=str(e["call_id"]),
            direction=e.get("direction"), from_phone=e.get("from"), to_phone=e.get("to"),
            agent_phone=e.get("agent_phone"), status=e.get("status"), duration_seconds=e.get("duration"),
            recording_url=e.get("recording_url"), ivr_choice=e.get("ivr") or e.get("digits"), step=e.get("step"),
        ) for e in params.get("events", [])]


# ------------------------------------------------------------------ Exotel
EXOTEL_STATUS = {"completed": "completed", "no-answer": "no_answer", "busy": "busy", "failed": "failed",
                 "canceled": "cancelled", "cancelled": "cancelled"}


class ExotelTelephony:
    """Exotel adapter.

    Inbound calls: the Exotel flow calls our Passthru URLs, one per stage:
        /webhooks/telephony/incoming   first applet, before the IVR menu
        /webhooks/telephony/answered   after the Connect applet, when an agent picks up
        /webhooks/telephony/completed  at the end of the flow (carries RecordingUrl)
    Click-to-call uses the Calls/connect API with a status callback to /webhooks/telephony/completed.
    Each URL carries ?token=<MMPMS_TELEPHONY_WEBHOOK_TOKEN>, because Exotel doesn't sign requests;
    also restrict the webhook path to Exotel's IP ranges in the WAF.

    Check the parameter names below against Exotel's current documentation during integration.
    """

    name = "exotel"

    def __init__(self, sid: str, api_key: str, api_token: str, subdomain: str, caller_id: str,
                 webhook_token: str, reminder_flow_url: str = "") -> None:
        self._base = f"https://{subdomain}/v1/Accounts/{sid}"
        self._reminder_flow_url = reminder_flow_url
        self._auth = (api_key, api_token)
        self._caller_id = caller_id
        self._webhook_token = webhook_token
        self._http = httpx.Client(timeout=15.0, follow_redirects=False)

    def connect_call(self, agent_phone: str, patient_phone: str, status_callback_url: str) -> str:
        # Exotel dials "From" (the agent) first, then "To" (the patient), showing CallerId.
        response = self._http.post(f"{self._base}/Calls/connect.json", auth=self._auth, data={
            "From": agent_phone, "To": patient_phone, "CallerId": self._caller_id, "Record": "true",
            "StatusCallback": status_callback_url, "StatusCallbackEvents[0]": "terminal",
        })
        if response.status_code >= 400:
            raise TelephonyError(f"Exotel refused the call ({response.status_code})")
        return str(response.json()["Call"]["Sid"])

    def start_reminder_call(self, patient_phone: str, status_callback_url: str) -> str:
        # Connects the patient to the reminder flow in Exotel. That flow reads the script from
        # /webhooks/telephony/script, gathers a key, and sends it to /webhooks/telephony/keypress.
        if not self._reminder_flow_url:
            raise TelephonyError("MMPMS_EXOTEL_REMINDER_FLOW_URL is not set")
        response = self._http.post(f"{self._base}/Calls/connect.json", auth=self._auth, data={
            "From": patient_phone, "CallerId": self._caller_id, "Url": self._reminder_flow_url, "Record": "false",
            "StatusCallback": status_callback_url, "StatusCallbackEvents[0]": "terminal",
        })
        if response.status_code >= 400:
            raise TelephonyError(f"Exotel refused the reminder call ({response.status_code})")
        return str(response.json()["Call"]["Sid"])

    def set_agent_available(self, agent_id: str, available: bool) -> None:
        # Wire this to Exotel's user availability API once the account is set up. Until then agents
        # are switched on and off in the Exotel dashboard, and presence here is informational.
        log.warning("Exotel agent availability not wired yet: agent %s -> %s", agent_id, available)

    def download_recording(self, url: str, max_bytes: int) -> bytes:
        with self._http.stream("GET", url, auth=self._auth) as response:
            if response.status_code != 200:
                raise TelephonyError(f"recording download failed ({response.status_code})")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise TelephonyError("recording is larger than allowed")
                chunks.append(chunk)
        return b"".join(chunks)

    def delete_recording(self, provider_call_id: str) -> bool:
        # Exotel has no per-call delete in its public API; set the shortest recording retention in
        # the Exotel account instead. Returning False is recorded on the call.
        return False

    def verify(self, token: str | None, headers: Mapping[str, str]) -> bool:
        return _token_ok(self._webhook_token, token)

    def parse(self, stage: str, params: Mapping[str, Any]) -> list[CallEvent]:
        sid = str(params.get("CallSid") or "")
        if not sid or stage not in ("incoming", "answered", "completed", "agent_missed", "keypress"):
            return []
        raw_status = str(params.get("Status") or params.get("DialCallStatus") or "completed").lower()
        duration = params.get("DialCallDuration") or params.get("ConversationDuration")
        return [CallEvent(
            event_key=f"{stage}:{sid}:{params.get('step') or ''}:{params.get('digits') or ''}",
            kind=stage,
            provider_call_id=sid,
            direction="outbound" if str(params.get("Direction", "")).startswith("outbound") else "inbound",
            from_phone=params.get("CallFrom") or params.get("From"),
            to_phone=params.get("CallTo") or params.get("To"),
            agent_phone=params.get("DialWhomNumber"),
            status=EXOTEL_STATUS.get(raw_status, "completed") if stage == "completed" else None,
            duration_seconds=int(duration) if str(duration or "").isdigit() else None,
            recording_url=params.get("RecordingUrl") or None,
            ivr_choice=(str(params.get("digits") or "").strip('"') or None),
            step=str(params.get("step")) if params.get("step") else None,
        )]
