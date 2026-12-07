"""Telephony providers: a mock for local work and an Exotel adapter.

The platform only sees normalised CallEvents:
  incoming      a patient's call reached the IVR (Exotel's pre-call webhook)
  answered      an agent picked up; drives the screen pop
  completed     the call ended; may carry a recording URL
  agent_missed  a call was offered to an agent who didn't answer
  agent_dialled the provider started ringing one agent (Exotel's popup "Dial"); `at` is when
  agent_ended   the provider's call to one agent ended, answered or not (Exotel's popup "Terminal")
  keypress      the patient pressed a key in a reminder call (step says which menu)

The emergency option (key 9) is configured inside the Exotel flow and never depends on this code.
"""

import hmac
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from mmpms import timeutil

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallEvent:
    event_key: str
    kind: str  # incoming | answered | completed | agent_missed | agent_dialled | agent_ended | keypress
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
    at: float | None = None  # agent events: when we received it (unix seconds), to time each agent's ringing


class TelephonyError(Exception):
    pass


class TelephonyProvider(Protocol):
    name: str

    def connect_call(self, agent_phone: str, patient_phone: str, status_callback_url: str) -> str: ...

    def start_reminder_call(self, patient_phone: str, status_callback_url: str) -> str: ...

    def set_agent_available(self, agent_id: str, available: bool, phone: str | None = None) -> None: ...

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

    def set_agent_available(self, agent_id: str, available: bool, phone: str | None = None) -> None:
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
            at=e.get("at"),
        ) for e in params.get("events", [])]


# ------------------------------------------------------------------ Exotel
EXOTEL_STATUS = {"completed": "completed", "no-answer": "no_answer", "busy": "busy", "failed": "failed",
                 "canceled": "cancelled", "cancelled": "cancelled"}
# The Connect applet's popup URL reports each agent leg. Dial and Terminal time each agent's ringing;
# Answered drives the screen pop. Ringing (not always reported) adds nothing.
EXOTEL_AGENT_EVENTS = {"dial": "agent_dialled", "answered": "answered", "terminal": "agent_ended"}
_DIGITS = re.compile(r"\D")


def _digits(phone: str | None) -> str:
    return _DIGITS.sub("", phone or "")


class ExotelTelephony:
    """Exotel adapter.

    Inbound calls: the Exotel flow calls our URLs:
        /webhooks/telephony/incoming   Passthru, first applet, before the IVR menu
        /webhooks/telephony/agent      the Connect applet's popup URL: Exotel reports each agent leg
                                       (EventType Dial, Ringing, Answered, Terminal); Answered drives the
                                       screen pop. Exotel enables Answered events per account on request.
        /webhooks/telephony/completed  Passthru right after the Connect applet (carries RecordingUrl)
    Click-to-call and reminder calls use the Calls/connect API, with a JSON status callback to
    /webhooks/telephony/completed (Exotel's default, multipart, isn't read).
    Each URL carries ?token=<MMPMS_TELEPHONY_WEBHOOK_TOKEN>, because Exotel doesn't sign requests;
    also restrict the webhook path to Exotel's IP ranges in the WAF.

    Agent availability goes to Exotel's Users API (v2): each agent's telephony_agent_id is their
    Exotel user ID, and their phone device is switched on or off.

    Parameter names follow Exotel's documentation (Passthru, popup, StatusCallback, Users API);
    confirm them with a test call through each path before go-live.
    """

    name = "exotel"

    def __init__(self, sid: str, api_key: str, api_token: str, subdomain: str, caller_id: str,
                 webhook_token: str, reminder_flow_url: str = "", users_host: str = "ccm-api.in.exotel.com") -> None:
        self._base = f"https://{subdomain}/v1/Accounts/{sid}"
        self._users = f"https://{users_host}/v2/accounts/{sid}/users"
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
            "StatusCallbackContentType": "application/json",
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
            "StatusCallbackContentType": "application/json",
        })
        if response.status_code >= 400:
            raise TelephonyError(f"Exotel refused the reminder call ({response.status_code})")
        return str(response.json()["Call"]["Sid"])

    def set_agent_available(self, agent_id: str, available: bool, phone: str | None = None) -> None:
        """Switches the agent's phone on or off in Exotel, so its Connect applet only dials agents who
        are available. Exotel lets one device per user be on: switching on turns their other phones
        off. Only phone-number devices can be switched through the API, not SIP softphones.
        """
        user_url = f"{self._users}/{quote(agent_id, safe='')}"
        response = self._http.get(user_url, params={"fields": "devices"}, auth=self._auth)
        every = self._user_data(response, agent_id).get("devices") or []
        devices = [d for d in every if d.get("type") == "tel"]
        softphones_on = [d for d in every if d.get("type") != "tel" and d.get("available")]
        if softphones_on:
            # Exotel's API can't switch a SIP softphone; while one is on it keeps ringing, and no
            # other device can be switched on.
            log.warning("EXOTEL_SOFTPHONE_ON agent=%s: switch it off in Exotel; the PMS can't", agent_id)
            if available:
                raise TelephonyError(f"Exotel user {agent_id} has a SIP softphone switched on; switch it off in "
                                     "Exotel so the PMS can manage their phone")
        changes: list[tuple[dict[str, Any], bool]] = []
        if available:
            target = self._device_for(agent_id, devices, phone)
            changes += [(d, False) for d in devices if d.get("available") and d.get("id") != target.get("id")]
            if not target.get("available"):
                changes.append((target, True))
        else:
            changes += [(d, False) for d in devices if d.get("available")]
        for device, on in changes:
            response = self._http.put(f"{user_url}/devices/{quote(str(device.get('id')), safe='')}",
                                      json={"available": on}, auth=self._auth)
            self._user_data(response, agent_id)
        log.info("Exotel agent %s is now %s", agent_id, "available" if available else "unavailable")

    @staticmethod
    def _user_data(response: httpx.Response, agent_id: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        body = payload.get("response") if isinstance(payload, dict) else None
        if isinstance(body, list):  # the list endpoints wrap each record
            body = body[0] if body else None
        # Exotel can report a failure inside an HTTP 200, in the envelope's status and code.
        failed = isinstance(body, dict) and (str(body.get("status", "")).lower() == "failure"
                                             or str(body.get("code", "200")).isdigit() and int(body["code"]) >= 400)
        if response.status_code >= 400 or not isinstance(body, dict) or failed:
            error = (body or {}).get("error_data") if isinstance(body, dict) else None
            code = (error or {}).get("code") if isinstance(error, dict) else None
            status = body.get("code") if failed and isinstance(body, dict) else response.status_code
            raise TelephonyError(f"Exotel refused the change for agent {agent_id} "
                                 f"({status}{f', code {code}' if code else ''})")
        return body.get("data") or {}

    @staticmethod
    def _device_for(agent_id: str, devices: list[dict[str, Any]], phone: str | None) -> dict[str, Any]:
        """The device to switch on: the one with the agent's phone number in the PMS, or their only one."""
        if phone:
            matches = [d for d in devices if _digits(d.get("contact_uri")) == _digits(phone)]
        else:
            matches = devices if len(devices) == 1 else []
        if not matches:
            raise TelephonyError(f"Exotel user {agent_id} has no phone device matching the PMS; "
                                 "check their number in Staff and in Exotel")
        if not matches[0].get("verified", True):
            raise TelephonyError(f"Exotel user {agent_id}'s phone isn't verified in Exotel yet")
        return matches[0]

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
        if not sid or stage not in ("incoming", "answered", "completed", "agent_missed", "keypress", "agent"):
            return []
        if stage == "agent":
            kind = EXOTEL_AGENT_EVENTS.get(str(params.get("EventType") or "").lower())
            if kind is None:  # Ringing changes nothing here
                return []
            agent = str(params.get("DialWhomNumber") or "")
            now = timeutil.now().timestamp()
            # The same agent can be rung more than once in one call, so the key names the moment too:
            # Exotel's CurrentTime when it sends one (a retry repeats it), otherwise the second we got it.
            moment = str(params.get("CurrentTime") or int(now))
            return [CallEvent(event_key=f"agent:{sid}:{kind}:{agent}:{moment}", kind=kind, provider_call_id=sid,
                              from_phone=params.get("From") or params.get("CallFrom"), agent_phone=agent or None,
                              at=now)]
        raw_status = str(params.get("Status") or params.get("DialCallStatus") or "completed").lower()
        duration = params.get("DialCallDuration")
        if duration is None or duration == "":
            duration = params.get("ConversationDuration")  # the status callback's name for it
        return [CallEvent(
            event_key=f"{stage}:{sid}:{params.get('step') or ''}:{params.get('digits') or ''}",
            kind=stage,
            provider_call_id=sid,
            direction="outbound" if str(params.get("Direction", "")).startswith("outbound") else "inbound",
            from_phone=params.get("CallFrom") or params.get("From"),
            to_phone=params.get("CallTo") or params.get("To"),
            agent_phone=params.get("DialWhomNumber"),
            status=EXOTEL_STATUS.get(raw_status, "completed") if stage == "completed" else None,
            duration_seconds=int(duration) if str(duration if duration is not None else "").isdigit() else None,
            recording_url=params.get("RecordingUrl") or None,
            ivr_choice=(str(params.get("digits") or "").strip('"') or None),
            step=str(params.get("step")) if params.get("step") else None,
        )]
