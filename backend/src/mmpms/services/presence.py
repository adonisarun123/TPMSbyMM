"""Agent presence, kept in Valkey.

Exotel decides which agent gets each call; we only tell it who is available. Agents' browsers
send a heartbeat every 20 seconds over the WebSocket. Every minute the worker's sweep marks anyone
silent for 60 seconds as offline, so calls never ring an empty desk.

Keys:
  presence:status      hash   staff_id -> available | busy | wrap_up | away | offline
  presence:heartbeat   zset   staff_id -> last heartbeat (unix seconds)
  presence:wrap_up     zset   staff_id -> when wrap-up ends
  presence:started_at  string when this Valkey started tracking; after a restart the sweep waits
                              one heartbeat interval so agents can check in again first
  presence:leg:<call>:<staff>  string when the provider started ringing that agent (kept an hour)
Real-time events go out on the "agent-events:<db>" channel (see channel()) to every api task, which
forwards them to the right WebSockets.
"""

import json
import logging
import uuid
from functools import lru_cache
from typing import Any

import redis
from redis.connection import parse_url

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.infra import get_queue

log = logging.getLogger(__name__)

STATUS = "presence:status"
HEARTBEAT = "presence:heartbeat"
WRAP_UP = "presence:wrap_up"
STARTED = "presence:started_at"
LEG = "presence:leg:"  # + provider call id + staff id -> when the provider started ringing them
CHANNEL = "agent-events"  # the prefix; channel() adds the database number
STATUSES = ("available", "busy", "wrap_up", "away", "offline")
AGENT_SETTABLE = ("available", "away")
RESTART_GRACE_SECONDS = 30


@lru_cache
def valkey() -> redis.Redis:
    return redis.Redis.from_url(get_settings().valkey_url, decode_responses=True, socket_timeout=5)


def _now() -> float:
    return timeutil.now().timestamp()


def channel() -> str:
    """The pub/sub channel for real-time events. Pub/sub is shared by every database on a Valkey
    server, so the name carries the database in use: the tests (db 1) and a local dev server (db 0)
    on one Valkey don't receive each other's events. In AWS each environment has its own Valkey."""
    return f"{CHANNEL}:{parse_url(get_settings().valkey_url).get('db', 0)}"


def publish(payload: dict[str, Any], staff_id: uuid.UUID | None = None, supervisors: bool = False) -> None:
    """Send a real-time event to one agent's sockets, every supervisor's, or both (each socket once)."""
    message = {"staff_id": str(staff_id) if staff_id else None, "supervisors": supervisors, "payload": payload}
    valkey().publish(channel(), json.dumps(message, default=str))


def get_status(staff_id: uuid.UUID) -> str:
    return valkey().hget(STATUS, str(staff_id)) or "offline"


def set_status(staff_id: uuid.UUID, status: str) -> str:
    if status not in STATUSES:
        raise ValueError(status)
    previous = get_status(staff_id)
    if previous == status:
        return status
    pipe = valkey().pipeline()
    pipe.hset(STATUS, str(staff_id), status)
    if status != "wrap_up":
        pipe.zrem(WRAP_UP, str(staff_id))
    pipe.execute()
    if (previous == "available") != (status == "available"):
        # Exotel is told through the queue, with retries, so a slow API never blocks the agent.
        try:
            get_queue().send({"type": "agent_availability", "staff_id": str(staff_id),
                              "available": status == "available"})
        except Exception:  # noqa: BLE001 - the status change itself must still happen
            log.exception("could not queue the availability update for %s", staff_id)
    # One message for the agent and the supervisors, so a supervisor who also takes calls gets
    # their own change once, not twice.
    publish({"type": "presence", "staff_id": str(staff_id), "status": status}, staff_id=staff_id, supervisors=True)
    return status


def heartbeat(staff_id: uuid.UUID) -> None:
    v = valkey()
    v.setnx(STARTED, int(_now()))
    v.zadd(HEARTBEAT, {str(staff_id): _now()})


def connected(staff_id: uuid.UUID) -> str:
    heartbeat(staff_id)
    status = get_status(staff_id)
    if status == "offline":
        status = set_status(staff_id, "away")  # agents choose "available" themselves
    return status


def call_answered(staff_id: uuid.UUID) -> None:
    set_status(staff_id, "busy")


def call_ended(staff_id: uuid.UUID) -> None:
    if get_status(staff_id) in ("busy", "available"):
        set_status(staff_id, "wrap_up")
        valkey().zadd(WRAP_UP, {str(staff_id): _now() + get_settings().wrap_up_seconds})


def leg_dialled(provider_call_id: str, staff_id: uuid.UUID, at: float) -> None:
    valkey().set(f"{LEG}{provider_call_id}:{staff_id}", at, ex=3600)


def leg_ring_seconds(provider_call_id: str, staff_id: uuid.UUID, ended_at: float) -> float | None:
    """How long the provider rang this agent before their leg ended; None if the start wasn't seen."""
    started = valkey().getdel(f"{LEG}{provider_call_id}:{staff_id}")
    return ended_at - float(started) if started else None


def agent_missed(staff_id: uuid.UUID) -> None:
    if get_status(staff_id) == "available":
        set_status(staff_id, "away")
        publish({"type": "missed_call", "message": "You missed a call, so you've been set to away."}, staff_id)


def sweep() -> dict[str, int]:
    """Run every minute: end finished wrap-ups and take silent agents offline."""
    v = valkey()
    now = _now()
    started = v.get(STARTED)
    if started is None:
        v.set(STARTED, int(now))  # Valkey restarted: give agents one interval to check in
        return {"offline": 0, "wrapped": 0, "grace": 1}
    wrapped = 0
    for staff_id in v.zrangebyscore(WRAP_UP, "-inf", now):
        if get_status(uuid.UUID(staff_id)) == "wrap_up":
            set_status(uuid.UUID(staff_id), "available")
            wrapped += 1
        v.zrem(WRAP_UP, staff_id)
    if now - float(started) < RESTART_GRACE_SECONDS:
        return {"offline": 0, "wrapped": wrapped, "grace": 1}
    offline = 0
    for staff_id in v.zrangebyscore(HEARTBEAT, "-inf", now - get_settings().heartbeat_timeout_seconds):
        v.zrem(HEARTBEAT, staff_id)
        if get_status(uuid.UUID(staff_id)) != "offline":
            set_status(uuid.UUID(staff_id), "offline")
            offline += 1
    return {"offline": offline, "wrapped": wrapped, "grace": 0}


def snapshot() -> dict[str, dict[str, Any]]:
    v = valkey()
    seen = dict(v.zrange(HEARTBEAT, 0, -1, withscores=True))
    return {staff_id: {"status": status, "last_seen": seen.get(staff_id)}
            for staff_id, status in v.hgetall(STATUS).items()}
