"""Agent WebSocket: presence heartbeats in, screen pops and presence changes out.

The browser connects to /ws/agent and sends its access token in the first message (never in the
URL, which would end up in load balancer logs). The socket closes when the token expires unless
the client has sent a fresh one. Every api task subscribes to the Valkey "agent-events" channel and
forwards each event to the sockets it holds, so it doesn't matter which task an agent connected to.
"""

import asyncio
import contextlib
import json
import logging
from collections import defaultdict

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from mmpms import timeutil
from mmpms.auth import StaffPrincipal, authenticate_staff
from mmpms.config import get_settings
from mmpms.db import session_scope
from mmpms.errors import DomainError
from mmpms.models import StaffUser
from mmpms.roles import SEE_PRESENCE, TAKE_CALLS
from mmpms.services import presence

log = logging.getLogger(__name__)
router = APIRouter(tags=["realtime"])

AUTH_TIMEOUT_SECONDS = 5


class Hub:
    def __init__(self) -> None:
        self.agents: dict[str, set[WebSocket]] = defaultdict(set)
        self.supervisors: set[WebSocket] = set()
        # True once Valkey has confirmed the subscription: events published before then never arrive.
        self.listening = False

    def add(self, principal: StaffPrincipal, ws: WebSocket) -> None:
        self.agents[str(principal.id)].add(ws)
        if principal.role in SEE_PRESENCE:
            self.supervisors.add(ws)

    def remove(self, principal: StaffPrincipal, ws: WebSocket) -> None:
        self.agents[str(principal.id)].discard(ws)
        self.supervisors.discard(ws)

    async def deliver(self, message: dict) -> None:
        targets = set(self.agents.get(message.get("staff_id") or "", ()))
        if message.get("supervisors"):
            targets |= self.supervisors  # a set: a supervisor's own socket is sent the event once
        for ws in targets:
            with contextlib.suppress(Exception):
                await ws.send_json(message["payload"])

    async def listen(self) -> None:
        """Forward Valkey events to local sockets. Reconnects if Valkey restarts."""
        while True:
            try:
                client = aioredis.Redis.from_url(get_settings().valkey_url, decode_responses=True)
                async with client.pubsub() as pubsub:
                    await pubsub.subscribe(presence.CHANNEL)
                    async for item in pubsub.listen():
                        if item.get("type") == "subscribe":
                            self.listening = True
                        elif item.get("type") == "message":
                            await self.deliver(json.loads(item["data"]))
            except asyncio.CancelledError:
                self.listening = False
                raise
            except Exception:  # noqa: BLE001
                self.listening = False
                log.warning("lost the Valkey subscription; retrying in 2 seconds")
                await asyncio.sleep(2)


hub = Hub()


def _authenticate(token: str) -> StaffPrincipal:
    with session_scope() as session:
        return authenticate_staff(session, token)


def _still_allowed(staff_id: object) -> bool:
    with session_scope() as session:
        member = session.get(StaffUser, staff_id)
        return bool(member and member.is_active and member.role in TAKE_CALLS)


@router.websocket("/ws/agent")
async def agent_socket(ws: WebSocket) -> None:
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_json(), AUTH_TIMEOUT_SECONDS)
        principal = await run_in_threadpool(_authenticate, str(first.get("token", "")))
    except (TimeoutError, DomainError, ValueError, KeyError, WebSocketDisconnect):
        await ws.close(code=4401, reason="sign in first")
        return
    if principal.role not in TAKE_CALLS:
        await ws.close(code=4403, reason="your role does not take calls")
        return

    try:
        # Say hello (with the current status) before joining the hub, so it always arrives first.
        status = await run_in_threadpool(presence.connected, principal.id)
        await ws.send_json({"type": "hello", "status": status, "heartbeat_seconds": 20})
        hub.add(principal, ws)
        recheck = get_settings().ws_recheck_seconds
        while True:
            # Wake up at least every `recheck` seconds, even if the client sends nothing, so an expired
            # token or a disabled account stops receiving screen pops promptly.
            try:
                message = await asyncio.wait_for(ws.receive_json(), recheck)
            except TimeoutError:
                message = None
            if timeutil.now().timestamp() >= principal.expires_at:
                await ws.close(code=4401, reason="session expired")
                return
            if not await run_in_threadpool(_still_allowed, principal.id):
                await ws.close(code=4401, reason="account disabled")
                return
            if message is None:
                continue
            kind = message.get("type")
            if kind == "heartbeat":
                await run_in_threadpool(presence.heartbeat, principal.id)
            elif kind == "status" and message.get("status") in presence.AGENT_SETTABLE:
                try:
                    await run_in_threadpool(presence.set_status, principal.id, message["status"])
                except Exception:  # noqa: BLE001 - tell the agent; keep the connection
                    log.exception("status change failed for %s", principal.id)
                    await ws.send_json({"type": "error", "message": "Your status could not be changed. Try again."})
            elif kind == "token":
                # A refreshed token keeps the socket open past the first token's expiry.
                fresh = await run_in_threadpool(_authenticate, str(message.get("token", "")))
                if fresh.id != principal.id:
                    await ws.close(code=4401, reason="token belongs to someone else")
                    return
                principal = fresh
    except WebSocketDisconnect:
        pass
    except DomainError:
        await ws.close(code=4401, reason="sign in again")
    finally:
        hub.remove(principal, ws)

