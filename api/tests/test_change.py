from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.services.booking import (
    NotAvailable,
    TooLate,
    book_appointment,
    cancel_appointment,
    reschedule_appointment,
)


# Test ke liye ek time banata hai, jaise when("10:00").
def when(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-10T{hhmm}:00+05:30")


# Us time par appointment book karke uski id deta hai.
def book(db, ids, hhmm: str) -> int:
    return book_appointment(db, **ids, start_at=when(hhmm))


# Database se appointment ka start time padhta hai.
def start_of(db, appointment_id: int) -> datetime:
    return db.execute(
        text("SELECT start_at FROM appointments WHERE id = :id"), {"id": appointment_id}
    ).scalar_one()


# Shuru hone se 1 ghanta pehle cancel karna 2 ghante ki window ke andar hai, isliye mana hai.
def test_cancel_inside_window_is_refused(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    with pytest.raises(TooLate):
        cancel_appointment(
            db,
            salon_id=ids["salon_id"],
            appointment_id=appointment_id,
            now=when("10:00") - timedelta(hours=1),
        )


# 3 ghante pehle cancel karna window ke bahar hai, isliye chal jata hai.
def test_cancel_outside_window_works(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    assert cancel_appointment(
        db,
        salon_id=ids["salon_id"],
        appointment_id=appointment_id,
        now=when("10:00") - timedelta(hours=3),
    )


# Window har salon ki apni hoti hai: 0 karne par aakhri 10 minute pehle bhi cancel ho jata hai.
def test_window_can_be_changed_per_salon(db, ids) -> None:
    db.execute(
        text("UPDATE salons SET cancel_window_hours = 0 WHERE id = :id"), {"id": ids["salon_id"]}
    )
    appointment_id = book(db, ids, "10:00")

    assert cancel_appointment(
        db,
        salon_id=ids["salon_id"],
        appointment_id=appointment_id,
        now=when("10:00") - timedelta(minutes=10),
    )


# Reschedule ke baad appointment naye time par hoti hai aur purana time phir book ho sakta hai.
def test_reschedule_moves_the_appointment(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    reschedule_appointment(
        db, salon_id=ids["salon_id"], appointment_id=appointment_id, new_start_at=when("12:10")
    )

    assert start_of(db, appointment_id) == when("12:10")
    assert book(db, ids, "10:00")


# 10:00 ki appointment ko 10:10 par le jana chahiye, bhale hi naya time purane se takrata ho.
def test_reschedule_can_overlap_its_own_old_time(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    reschedule_appointment(
        db, salon_id=ids["salon_id"], appointment_id=appointment_id, new_start_at=when("10:10")
    )

    assert start_of(db, appointment_id) == when("10:10")


# Kisi aur ki booking wale time par jana mana hai.
def test_reschedule_into_another_booking_is_refused(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")
    book(db, ids, "12:00")

    with pytest.raises(NotAvailable):
        reschedule_appointment(
            db, salon_id=ids["salon_id"], appointment_id=appointment_id, new_start_at=when("12:10")
        )


# Window ke andar reschedule bhi mana hai.
def test_reschedule_inside_window_is_refused(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    with pytest.raises(TooLate):
        reschedule_appointment(
            db,
            salon_id=ids["salon_id"],
            appointment_id=appointment_id,
            new_start_at=when("15:00"),
            now=when("10:00") - timedelta(hours=1),
        )


# Jo appointment hai hi nahi, use reschedule karne par LookupError.
def test_reschedule_unknown_appointment(db, ids) -> None:
    with pytest.raises(LookupError):
        reschedule_appointment(
            db, salon_id=ids["salon_id"], appointment_id=0, new_start_at=when("12:10")
        )


# Cancel ho chuki appointment ko dobara reschedule nahi kar sakte.
def test_reschedule_cancelled_appointment_is_refused(db, ids) -> None:
    appointment_id = book(db, ids, "10:00")

    cancel_appointment(
        db,
        salon_id=ids["salon_id"],
        appointment_id=appointment_id,
    )

    with pytest.raises(LookupError):
        reschedule_appointment(
            db,
            salon_id=ids["salon_id"],
            appointment_id=appointment_id,
            new_start_at=when("12:10"),
        )
