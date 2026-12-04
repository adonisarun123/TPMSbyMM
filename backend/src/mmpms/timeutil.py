"""Time helpers. All stored times are UTC; the hospital's local time is used only for rules and display."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from mmpms.config import get_settings


class Clock:
    """Replaceable clock so tests can fix the current time."""

    def __init__(self) -> None:
        self._fixed: datetime | None = None

    def now(self) -> datetime:
        return self._fixed if self._fixed is not None else datetime.now(UTC)

    def set(self, value: datetime | None) -> None:
        if value is not None and value.tzinfo is None:
            raise ValueError("clock times must be timezone-aware")
        self._fixed = value

    def advance(self, delta: timedelta) -> None:
        self._fixed = self.now() + delta


clock = Clock()


def now() -> datetime:
    return clock.now()


def hospital_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def to_local(value: datetime) -> datetime:
    return value.astimezone(hospital_tz())


def local_datetime(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=hospital_tz())


def in_send_window(value: datetime) -> bool:
    settings = get_settings()
    local = to_local(value).time()
    return settings.send_window_start <= local < settings.send_window_end


def pull_into_send_window(value: datetime) -> datetime:
    """Move a planned send time earlier so it falls inside the sending window.

    Moving earlier (never later) keeps reminders ahead of the appointment.
    """
    settings = get_settings()
    local = to_local(value)
    if settings.send_window_start <= local.time() < settings.send_window_end:
        return value
    latest = timedelta(minutes=30)
    if local.time() >= settings.send_window_end:
        moved = local_datetime(local.date(), settings.send_window_end) - latest
    else:
        moved = local_datetime(local.date() - timedelta(days=1), settings.send_window_end) - latest
    return moved.astimezone(UTC)


def next_window_start(value: datetime) -> datetime:
    """The next moment at or after `value` that is inside the sending window."""
    settings = get_settings()
    if in_send_window(value):
        return value
    local = to_local(value)
    day = local.date() if local.time() < settings.send_window_start else local.date() + timedelta(days=1)
    return local_datetime(day, settings.send_window_start).astimezone(UTC)
