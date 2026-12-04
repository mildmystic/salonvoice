from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services.booking import (
    NotAvailable,
    SlotTaken,
    available_slots,
    book_appointment,
    cancel_appointment,
    insert_appointment,
)

# Is file ka kaam: Check karna ki booking service correctly appointment
#  book, reject aur cancel kar rahi hai.


def when(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-10T{hhmm}:00+05:30")


# Given time ko timezone-aware datetime mein convert karta hai.


def book(db, ids, hhmm: str) -> int:
    return book_appointment(db, **ids, start_at=when(hhmm))


# Test ke andar appointment book karne ka shortcut hai.


def test_any_minute_can_be_booked(db, ids) -> None:
    appointment_id = book(db, ids, "12:10")
    # Check karta hai ki appointment sirf 15-minute grid par hi book karna compulsory nahi hai.
    length = db.execute(
        text("SELECT end_at - start_at FROM appointments WHERE id = :id"), {"id": appointment_id}
    ).scalar_one()
    assert length == timedelta(minutes=30)


def test_gap_after_a_booking_is_enforced(db, ids) -> None:
    book(db, ids, "10:00")  # ends 10:30
    # Check karta hai ki existing booking ke baad 10-minute buffer maintain ho.
    with pytest.raises(NotAvailable):
        book(db, ids, "10:35")
    assert book(db, ids, "10:40")


def test_database_refuses_an_overlap_that_slipped_past(db, ids) -> None:
    book(db, ids, "10:00")
    # Check karta hai ki agar application-level availability check ke baad bhi
    # overlapping booking insert karne ki koshish ho, toh database usse reject kare.
    with pytest.raises(SlotTaken):
        insert_appointment(db, **ids, start_at=when("10:15"), end_at=when("10:45"))


def test_cancelled_time_can_be_booked_again(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")
    # Check karta hai ki appointment cancel hone ke baad same time dobara book ho sakta hai.
    assert cancel_appointment(db, salon_id=ids["salon_id"], appointment_id=appointment_id)
    assert book(db, ids, "10:00")


def test_unknown_service_is_rejected(db, ids) -> None:
    with pytest.raises(LookupError):
        book_appointment(
            db, **{**ids, "service_id": 0}, start_at=when("10:00")
        )  # as zero id exist ni krti toh lookuperror dena chahiye


# Check karta hai ki agar customer invalid service ID deta hai, toh booking reject ho.


def test_booked_time_disappears_from_the_slot_list(db, ids) -> None:
    book(db, ids, "12:00")  # blocks 11:50 to 12:40 once the gap is counted
    # Check karta hai ki appointment book hone ke baad woh time
    #  available slots mein dobara show na ho.
    slots = available_slots(
        db,
        salon_id=ids["salon_id"],
        staff_id=ids["staff_id"],
        service_id=ids["service_id"],
        day=date(2026, 12, 10),
    )
    shown = [slot.strftime("%H:%M") for slot in slots]

    assert "11:15" in shown
    assert "12:00" not in shown
    assert "12:30" not in shown
    assert "12:45" in shown


def test_second_cancel_returns_false(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    assert cancel_appointment(db, salon_id=ids["salon_id"], appointment_id=appointment_id) is True

    assert cancel_appointment(db, salon_id=ids["salon_id"], appointment_id=appointment_id) is False


# Check karta hai ki same appointment ko do baar cancel karne par second attempt False return kare
