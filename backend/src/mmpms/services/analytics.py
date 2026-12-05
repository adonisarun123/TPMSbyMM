"""Aggregate reports for supervisors and admins: counts and rates only, never a patient.

Days are hospital-local (IST). A call or callback belongs to the day it started; a message to the
day it was created; an appointment to the day it is for.
"""

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, and_, cast, func, select
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.errors import BadRequest
from mmpms.models import Appointment, Call, CallTask, Message, MessageTemplate

MAX_DAYS = 92
LIVE = ("initiated", "ringing", "in_progress")  # calls not finished yet: neither answered nor abandoned


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _local_day(column: Any) -> Any:
    return cast(func.timezone(get_settings().timezone, column), Date)


def report(session: Session, start: date, end: date) -> dict[str, Any]:
    if end < start:
        raise BadRequest("the end date is before the start date")
    if (end - start).days + 1 > MAX_DAYS:
        raise BadRequest(f"choose at most {MAX_DAYS} days")
    settings = get_settings()
    since: datetime = timeutil.local_datetime(start, datetime.min.time())
    until: datetime = timeutil.local_datetime(end + timedelta(days=1), datetime.min.time())
    sla = timedelta(seconds=settings.call_answer_sla_seconds)

    # ---------------------------------------------------------------- inbound calls
    inbound = and_(Call.direction == "inbound", Call.purpose == "conversation",
                   Call.started_at >= since, Call.started_at < until)
    answered = Call.answered_at.is_not(None)
    abandoned = and_(Call.answered_at.is_(None), Call.status.not_in(LIVE))
    wait = func.extract("epoch", Call.answered_at - Call.started_at)
    row = session.execute(select(
        func.count(),
        func.count().filter(answered),
        func.count().filter(abandoned),
        func.count().filter(and_(answered, Call.answered_at - Call.started_at <= sla)),
        func.avg(wait).filter(answered),
    ).where(inbound)).one()
    offered, answered_n, abandoned_n, in_sla, avg_wait = row
    finished = answered_n + abandoned_n
    outbound = session.execute(select(func.count(), func.count().filter(answered)).where(
        Call.direction == "outbound", Call.purpose == "conversation",
        Call.started_at >= since, Call.started_at < until)).one()

    # ---------------------------------------------------------------- callbacks (call list)
    task_window = and_(CallTask.created_at >= since, CallTask.created_at < until)
    to_close = func.extract("epoch", CallTask.closed_at - CallTask.created_at)
    created_n, closed_n, closed_in_sla, median_close = session.execute(select(
        func.count(),
        func.count().filter(CallTask.closed_at.is_not(None)),
        func.count().filter(CallTask.closed_at - CallTask.created_at <= timedelta(hours=settings.callback_sla_hours)),
        func.percentile_cont(0.5).within_group(to_close).filter(CallTask.closed_at.is_not(None)),
    ).where(task_window)).one()
    open_now = session.scalar(select(func.count()).select_from(CallTask).where(CallTask.status == "open"))

    # ---------------------------------------------------------------- messages by template and channel
    delivered = Message.status.in_(("delivered", "read"))
    failed = Message.status.in_(("failed", "undelivered"))
    template = func.coalesce(MessageTemplate.key, "free text reply")
    messages = []
    for key, channel, sent, delivered_n, read_n, failed_n in session.execute(
            select(template, Message.channel, func.count(), func.count().filter(delivered),
                   func.count().filter(Message.status == "read"), func.count().filter(failed))
            .outerjoin(MessageTemplate, MessageTemplate.id == Message.template_id)
            .where(Message.direction == "outbound", Message.status != "queued",
                   Message.created_at >= since, Message.created_at < until)
            .group_by(template, Message.channel).order_by(func.count().desc())):
        messages.append({
            "template": key, "channel": channel, "sent": sent, "delivered": delivered_n, "read": read_n,
            "failed": failed_n, "delivery_rate": _rate(delivered_n, sent),
            # SMS has no read receipts, so a read rate would always look like zero.
            "read_rate": _rate(read_n, sent) if channel == "whatsapp" else None,
            "failure_rate": _rate(failed_n, sent),
        })

    # ---------------------------------------------------------------- appointments
    visits = and_(Appointment.starts_at >= since, Appointment.starts_at < until)
    by_source = dict(session.execute(select(Appointment.source, func.count()).where(visits)
                                     .group_by(Appointment.source)).all())
    by_status = dict(session.execute(select(Appointment.status, func.count()).where(visits)
                                     .group_by(Appointment.status)).all())
    attended, no_show = by_status.get("completed", 0), by_status.get("no_show", 0)

    # ---------------------------------------------------------------- per day
    days = {start + timedelta(days=i): {"inbound": 0, "answered": 0, "abandoned": 0}
            for i in range((end - start).days + 1)}
    day = _local_day(Call.started_at)
    for d, n, a, ab in session.execute(
            select(day, func.count(), func.count().filter(answered), func.count().filter(abandoned))
            .where(inbound).group_by(day)):
        if d in days:
            days[d].update(inbound=n, answered=a, abandoned=ab)

    return {
        "from": start.isoformat(), "to": end.isoformat(),
        "calls": {
            "offered": offered, "answered": answered_n, "abandoned": abandoned_n,
            "answer_rate": _rate(answered_n, finished), "abandon_rate": _rate(abandoned_n, finished),
            "answered_within_target": in_sla, "service_level": _rate(in_sla, finished),
            "target_seconds": settings.call_answer_sla_seconds, "target_rate": settings.call_answer_sla_target,
            "average_wait_seconds": round(float(avg_wait), 1) if avg_wait is not None else None,
            "outbound": outbound[0], "outbound_connected": outbound[1],
        },
        "callbacks": {
            "created": created_n, "closed": closed_n, "closed_within_target": closed_in_sla,
            "within_target_rate": _rate(closed_in_sla, created_n), "target_hours": settings.callback_sla_hours,
            "median_hours_to_close": round(float(median_close) / 3600, 1) if median_close is not None else None,
            "open_now": open_now,
        },
        "messages": messages,
        "appointments": {
            "total": sum(by_source.values()), "by_source": by_source, "by_status": by_status,
            "no_show_rate": _rate(no_show, attended + no_show),
        },
        "daily": [{"day": d.isoformat(), **v} for d, v in days.items()],
    }

