"""Provider webhooks. Verify the signature, store each event once, queue it, answer 200 fast.

All real work happens in the worker, so a slow database never makes a provider retry.
"""

import json
import logging
from typing import Literal
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse

from mmpms.config import get_settings
from mmpms.db import session_scope
from mmpms.errors import BadRequest, Forbidden, Unauthorized, UnsupportedMediaType
from mmpms.infra import get_queue
from mmpms.providers import get_sms, get_whatsapp
from mmpms.providers.base import InboundEvent, StatusEvent
from mmpms.providers.factory import get_telephony
from mmpms.providers.telephony import CallEvent
from mmpms.services import calls, messaging

log = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def store_and_queue(provider: str, events: list[StatusEvent | InboundEvent]) -> int:
    with session_scope() as session:
        ids = messaging.store_events(session, provider, events)
    # Queued after commit. If this send fails, the worker's sweep picks the event up anyway.
    queue = get_queue()
    for event_id in ids:
        queue.send({"type": "webhook_event", "id": event_id})
    return len(ids)


async def _receive(request: Request, provider_name: str, verify, parse) -> dict[str, int]:
    body = await request.body()
    if not verify(body, request.headers):
        log.warning("rejected %s webhook with a bad signature", provider_name)
        raise Unauthorized("bad signature")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise BadRequest("body is not JSON") from exc
    stored = await run_in_threadpool(store_and_queue, provider_name, parse(payload))
    return {"stored": stored}


@router.post("/whatsapp")
async def whatsapp(request: Request) -> dict[str, int]:
    provider = get_whatsapp()
    return await _receive(request, provider.name, provider.verify_signature, provider.parse_webhook)


@router.get("/whatsapp", response_class=PlainTextResponse)
def whatsapp_verify(request: Request) -> str:
    """Meta's one-time subscription check."""
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == get_settings().meta_verify_token:
        return params.get("hub.challenge", "")
    raise Forbidden("verification failed")


@router.post("/sms")
async def sms(request: Request) -> dict[str, int]:
    """Delivery reports. The mock signs a JSON body; Exotel sends a form with a token in the URL."""
    provider = get_sms()
    body = await request.body()
    if not provider.verify_signature(body, request.headers, request.query_params):
        log.warning("rejected %s webhook with a bad signature", provider.name)
        raise Unauthorized("bad signature")
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise BadRequest("body is not JSON") from exc
    else:
        payload = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    stored = await run_in_threadpool(store_and_queue, provider.name, provider.parse_webhook(payload))
    return {"stored": stored}


# ------------------------------------------------------------------ telephony
def store_and_queue_calls(events: list[CallEvent]) -> int:
    with session_scope() as session:
        ids = calls.store_events(session, events)
    queue = get_queue()
    for event_id in ids:
        queue.send({"type": "webhook_event", "id": event_id})
    return len(ids)


def _reminder_script(call_id: str) -> str:
    with session_scope() as session:
        return calls.reminder_script(session, call_id)


@router.get("/telephony/script", response_class=PlainTextResponse)
async def telephony_script(request: Request) -> str:
    """The words Exotel's reminder flow reads out, in the patient's language."""
    if not get_telephony().verify(request.query_params.get("token"), request.headers):
        raise Unauthorized("bad token")
    call_id = request.query_params.get("CallSid") or request.query_params.get("call_id") or ""
    return await run_in_threadpool(_reminder_script, call_id)


@router.api_route("/telephony/{stage}", methods=["GET", "POST"])
async def telephony(stage: Literal["incoming", "answered", "completed", "agent_missed", "keypress", "agent"],
                    request: Request) -> dict[str, int]:
    """Exotel calls these with GET query parameters (Passthru, popup) or a JSON POST (status callbacks).

    Answer quickly and always the same way: the IVR and the emergency option must never wait on us.
    """
    provider = get_telephony()
    if not provider.verify(request.query_params.get("token"), request.headers):
        raise Unauthorized("bad token")
    params: dict[str, object] = dict(request.query_params)
    if request.method == "POST":
        body = await request.body()
        content_type = request.headers.get("content-type", "")
        if content_type.startswith("multipart/"):
            # Exotel's default for status callbacks; we ask for JSON when placing each call.
            log.error("telephony %s callback arrived as multipart; ask for StatusCallbackContentType=application/json",
                      stage)
            raise UnsupportedMediaType("send JSON or a URL-encoded form")
        if content_type.startswith("application/json"):
            try:
                params.update(json.loads(body or b"{}"))
            except ValueError as exc:
                raise BadRequest("body is not JSON") from exc
        else:
            params.update(dict(parse_qsl(body.decode("utf-8", "replace"))))
    params.pop("token", None)
    stored = await run_in_threadpool(store_and_queue_calls, provider.parse(stage, params))
    return {"stored": stored}
