"""Works out free appointment slots. Pure logic: no database, no web."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Rules:
    opens: time = time(10, 0)
    closes: time = time(20, 0)
    closed_weekdays: frozenset[int] = frozenset()  # Monday is 0
    buffer: timedelta = timedelta(minutes=10)
    step: timedelta = timedelta(minutes=15)
    timezone: str = "Asia/Kolkata"


@dataclass(frozen=True)
class Busy:
    """A time that is taken. start and end must carry a timezone."""

    start: datetime
    end: datetime


DEFAULT_RULES = Rules()


def free_slots(
    day: date,
    duration: timedelta,
    bookings: Iterable[Busy] = (),
    breaks: Iterable[Busy] = (),
    rules: Rules = DEFAULT_RULES,
    now: datetime | None = None,
) -> list[datetime]:
    """Start times, in salon time, for one staff member on one day."""
    if duration <= timedelta(0):
        raise ValueError("duration must be positive")
    if day.weekday() in rules.closed_weekdays:
        return []

    zone = ZoneInfo(rules.timezone)
    # Step in UTC so that clock changes (DST) cannot skew the arithmetic.
    start = datetime.combine(day, rules.opens, zone).astimezone(UTC)
    closing = datetime.combine(day, rules.closes, zone).astimezone(UTC)

    # Bookings need a gap on both sides; breaks do not.
    blocked = [(b.start - rules.buffer, b.end + rules.buffer) for b in bookings]
    blocked += [(b.start, b.end) for b in breaks]

    slots = []
    while start + duration <= closing:
        end = start + duration
        in_past = now is not None and start < now
        overlaps = any(start < busy_end and end > busy_start for busy_start, busy_end in blocked)
        if not in_past and not overlaps:
            slots.append(start.astimezone(zone))
        start += rules.step
    return slots


def is_free(
    start: datetime,
    duration: timedelta,
    bookings: Iterable[Busy] = (),
    breaks: Iterable[Busy] = (),
    rules: Rules = DEFAULT_RULES,
    now: datetime | None = None,
) -> bool:
    """Can this exact start time be booked? Any minute is allowed."""
    zone = ZoneInfo(rules.timezone)
    day = start.astimezone(zone).date()
    if duration <= timedelta(0) or day.weekday() in rules.closed_weekdays:
        return False
    start = start.astimezone(UTC)
    end = start + duration
    opening = datetime.combine(day, rules.opens, zone)
    closing = datetime.combine(day, rules.closes, zone)
    if start < opening or end > closing or (now is not None and start < now):
        return False
    blocked = [(b.start - rules.buffer, b.end + rules.buffer) for b in bookings]
    blocked += [(b.start, b.end) for b in breaks]
    return not any(start < busy_end and end > busy_start for busy_start, busy_end in blocked)
