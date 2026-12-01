from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.availability import Busy, Rules, free_slots, is_free

IST = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 12, 1)
HALF_HOUR = timedelta(minutes=30)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime.combine(DAY, time(hour, minute), IST)


def times(slots: list[datetime]) -> list[str]:
    return [slot.strftime("%H:%M") for slot in slots]


def test_empty_day_runs_from_opening_to_last_fit() -> None:
    slots = times(free_slots(DAY, HALF_HOUR))

    assert slots[0] == "10:00"
    assert slots[-1] == "19:30"


def test_booking_blocks_itself_and_the_gap_around_it() -> None:
    slots = times(free_slots(DAY, HALF_HOUR, bookings=[Busy(at(12), at(13))]))

    assert "11:15" in slots  # ends 11:45, gap respected
    assert "11:30" not in slots  # would end as the booking starts
    assert "13:00" not in slots
    assert "13:15" in slots


def test_break_has_no_gap() -> None:
    slots = times(free_slots(DAY, HALF_HOUR, breaks=[Busy(at(14), at(15))]))

    assert "13:30" in slots
    assert "14:00" not in slots
    assert "15:00" in slots


def test_closed_weekday_has_no_slots() -> None:
    rules = Rules(closed_weekdays=frozenset({DAY.weekday()}))

    assert free_slots(DAY, HALF_HOUR, rules=rules) == []


def test_past_times_are_not_offered() -> None:
    assert times(free_slots(DAY, HALF_HOUR, now=at(18, 50))) == ["19:00", "19:15", "19:30"]


def test_booking_given_in_utc_is_understood() -> None:
    utc = ZoneInfo("UTC")
    booking = Busy(at(10).astimezone(utc), at(11).astimezone(utc))

    assert times(free_slots(DAY, HALF_HOUR, bookings=[booking]))[0] == "11:15"


def test_service_longer_than_the_day() -> None:
    assert free_slots(DAY, timedelta(hours=11)) == []


def test_zero_duration_is_rejected() -> None:
    with pytest.raises(ValueError):
        free_slots(DAY, timedelta(0))


def test_dst_day_keeps_local_opening_time() -> None:
    rules = Rules(timezone="Europe/London")

    assert times(free_slots(date(2026, 3, 29), HALF_HOUR, rules=rules))[0] == "10:00"


def test_gap_between_two_bookings_is_too_small() -> None:
    bookings = [Busy(at(10), at(11)), Busy(at(11, 30), at(12, 30))]

    assert "11:00" not in times(free_slots(DAY, HALF_HOUR, bookings=bookings))


def test_any_minute_can_be_requested() -> None:
    assert is_free(at(12, 10), HALF_HOUR)


def test_requested_time_respects_the_gap() -> None:
    booking = Busy(at(11), at(12))

    assert not is_free(at(12, 5), HALF_HOUR, bookings=[booking])
    assert is_free(at(12, 10), HALF_HOUR, bookings=[booking])


def test_appointment_that_ends_after_closing_is_rejected() -> None:
    assert not is_free(at(19, 45), HALF_HOUR)
