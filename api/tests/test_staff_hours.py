from datetime import date, datetime, time

import pytest
from sqlalchemy import text

from app.services.booking import NotAvailable, available_slots, book_appointment

DAY = date(2026, 12, 10)
# Is file ka kaam: Check karna ki working hours,
# breaks aur days off correctly kaam kar rahe hain.


def run(db, statement: str, **params) -> None:  # Database mein SQL query execute karta hai.
    db.execute(text(statement), params)


def shown(db, ids) -> list[str]:
    slots = available_slots(
        db,  # available_slots() call karta hai aur returned slots ko
        salon_id=ids["salon_id"],  # readable time format mein convert karta hai.
        staff_id=ids["staff_id"],
        service_id=ids["service_id"],
        day=DAY,
    )
    return [slot.strftime("%H:%M") for slot in slots]


def test_day_off_has_no_slots_and_cannot_be_booked(db, ids) -> None:
    run(
        db,
        "INSERT INTO days_off (salon_id, staff_id, day) VALUES (:salon, :staff, :day)",
        salon=ids["salon_id"],
        staff=ids["staff_id"],
        day=DAY,
    )
    # Check karta hai ki agar staff kisi particular date par chhutti par hai, toh:
    assert shown(db, ids) == []  # Available slots [] hon.
    with pytest.raises(NotAvailable):  # us din appointment book karne par NotAvailable raise ho.
        book_appointment(db, **ids, start_at=datetime.fromisoformat("2026-12-10T12:00:00+05:30"))


def test_break_is_not_offered(db, ids) -> None:
    run(
        db,
        "INSERT INTO staff_breaks (salon_id, staff_id, weekday, starts, ends)"
        " VALUES (:salon, :staff, :weekday, :starts, :ends)",
        salon=ids["salon_id"],
        staff=ids["staff_id"],
        weekday=DAY.weekday(),
        starts=time(13, 0),
        ends=time(14, 0),
    )
    slots = shown(db, ids)

    assert "12:30" in slots  # ends exactly as the break starts
    assert "13:00" not in slots
    assert "13:45" not in slots
    assert "14:00" in slots


def test_custom_hours_are_used(db, ids) -> None:
    run(  # Check karta hai ki database mein custom working hours update
        db,  #  karne ke baad system wahi timings use kare.
        "UPDATE staff_hours SET opens = :opens, closes = :closes"
        " WHERE staff_id = :staff AND weekday = :weekday",
        opens=time(12, 0),
        closes=time(16, 0),
        staff=ids["staff_id"],
        weekday=DAY.weekday(),
    )
    slots = shown(db, ids)
    # Example:  Pehle: 10 AM–8 PM ,Update ke baad: 12 PM–4 PM
    # Expected: First slot: 12:00 PM, Last slot: 3:30 PM
    assert slots[0] == "12:00"
    assert slots[-1] == "15:30"


def test_no_hours_row_means_not_working(db, ids) -> None:
    run(  # Check karta hai ki agar kisi weekday ke liye staff_hours mein record nahi hai,
        db,  # toh us din koi slot offer nahi hona chahiye.
        "DELETE FROM staff_hours WHERE staff_id = :staff AND weekday = :weekday",
        staff=ids["staff_id"],
        weekday=DAY.weekday(),
    )

    assert shown(db, ids) == []


def test_booking_before_opening_is_refused(db, ids) -> None:
    with pytest.raises(NotAvailable):
        book_appointment(db, **ids, start_at=datetime.fromisoformat("2026-12-10T09:00:00+05:30"))


def test_saturday_is_closed(db, ids) -> None:
    saturday = date(2026, 12, 12)

    run(
        db,
        "DELETE FROM staff_hours WHERE staff_id = :staff AND weekday = :weekday",
        staff=ids["staff_id"],
        weekday=saturday.weekday(),
    )

    slots = available_slots(
        db,
        salon_id=ids["salon_id"],
        staff_id=ids["staff_id"],
        service_id=ids["service_id"],
        day=saturday,
    )

    assert slots == []
