"""Booking rules that need the database. The LLM never calls this directly."""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.services.availability import DEFAULT_RULES, Busy, Rules, free_slots, is_free


class NotAvailable(Exception):
    """Outside opening hours, in the past, or too close to another booking."""


class SlotTaken(Exception):
    """Someone else booked an overlapping time first."""


def _duration(conn: Connection, salon_id: int, service_id: int) -> timedelta:
    minutes = conn.execute(
        text("SELECT duration_minutes FROM services WHERE id = :id AND salon_id = :salon"),
        {"id": service_id, "salon": salon_id},
    ).scalar_one_or_none()
    if minutes is None:
        raise LookupError("service not found")
    return timedelta(minutes=minutes)


def _busy(conn: Connection, staff_id: int, low: datetime, high: datetime) -> list[Busy]:
    rows = conn.execute(
        text(
            "SELECT start_at, end_at FROM appointments"
            " WHERE staff_id = :staff AND status <> 'cancelled'"
            " AND start_at < :high AND end_at > :low"
        ),
        {"staff": staff_id, "low": low, "high": high},
    )
    return [Busy(row.start_at, row.end_at) for row in rows]


def available_slots(
    conn: Connection,
    *,
    salon_id: int,
    staff_id: int,
    service_id: int,
    day: date,
    rules: Rules = DEFAULT_RULES,
    now: datetime | None = None,
) -> list[datetime]:
    duration = _duration(conn, salon_id, service_id)
    low = datetime.combine(day - timedelta(days=1), time.min, UTC)
    busy = _busy(conn, staff_id, low, low + timedelta(days=3))
    return free_slots(day, duration, bookings=busy, rules=rules, now=now)


def insert_appointment(
    conn: Connection,
    *,
    salon_id: int,
    staff_id: int,
    service_id: int,
    customer_id: int,
    start_at: datetime,
    end_at: datetime,
) -> int:
    """Insert the row. The database itself refuses overlaps (no_double_booking)."""
    try:
        # A savepoint: if the insert fails, only this step is undone, not the whole transaction.
        with conn.begin_nested():
            return conn.execute(
                text(
                    "INSERT INTO appointments"
                    " (salon_id, staff_id, service_id, customer_id, start_at, end_at)"
                    " VALUES (:salon, :staff, :service, :customer, :start, :end)"
                    " RETURNING id"
                ),
                {
                    "salon": salon_id,
                    "staff": staff_id,
                    "service": service_id,
                    "customer": customer_id,
                    "start": start_at,
                    "end": end_at,
                },
            ).scalar_one()
    except IntegrityError as error:
        if "no_double_booking" in str(error):
            raise SlotTaken("that time was just taken") from error
        raise


def book_appointment(
    conn: Connection,
    *,
    salon_id: int,
    staff_id: int,
    service_id: int,
    customer_id: int,
    start_at: datetime,
    rules: Rules = DEFAULT_RULES,
    now: datetime | None = None,
) -> int:
    if start_at.tzinfo is None:
        raise ValueError("start_at must include a timezone")
    duration = _duration(conn, salon_id, service_id)
    busy = _busy(conn, staff_id, start_at - timedelta(days=1), start_at + timedelta(days=1))
    if not is_free(start_at, duration, bookings=busy, rules=rules, now=now):
        raise NotAvailable("that time cannot be booked")
    return insert_appointment(
        conn,
        salon_id=salon_id,
        staff_id=staff_id,
        service_id=service_id,
        customer_id=customer_id,
        start_at=start_at,
        end_at=start_at + duration,
    )


def cancel_appointment(conn: Connection, *, salon_id: int, appointment_id: int) -> bool:
    """True if a booked appointment was cancelled. Cancellation-window rules come later."""
    result = conn.execute(
        text(
            "UPDATE appointments SET status = 'cancelled'"
            " WHERE id = :id AND salon_id = :salon AND status = 'booked'"
        ),
        {"id": appointment_id, "salon": salon_id},
    )
    return result.rowcount == 1
