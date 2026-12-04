"""Booking rules that need the database. The LLM never calls this directly."""

# Is file ka kaam: Database se appointment ki information lena,
# availability check karna, appointment book karna aur cancel karna.
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.services.availability import Busy, Rules, free_slots, is_free


class NotAvailable(Exception):
    """Outside opening hours, in the past, or too close to another booking."""


# Check karta hai ki requested appointment time book ho sakta hai ya nahi.
# Agar time salon hours ke bahar hai, past mein hai ya kisi existing
# booking ke buffer mein aa raha hai, toh ye exception raise hota hai.


class SlotTaken(Exception):
    """Someone else booked an overlapping time first."""


def _duration(conn: Connection, salon_id: int, service_id: int) -> timedelta:
    minutes = conn.execute(  # ye function Database se selected service ki duration nikalta hai.
        text("SELECT duration_minutes FROM services WHERE id = :id AND salon_id = :salon"),
        {"id": service_id, "salon": salon_id},
    ).scalar_one_or_none()
    if minutes is None:
        raise LookupError(
            "service not found"
        )  # Agar service, database mein nahi milti, toh LookupError raise hoga.
    return timedelta(minutes=minutes)


def _busy(conn: Connection, staff_id: int, low: datetime, high: datetime) -> list[Busy]:
    rows = conn.execute(  # ye function Database se stylist ki existing appointments fetch
        # karta hai jo cancelled nahi hain.
        text(
            "SELECT start_at, end_at FROM appointments"
            " WHERE staff_id = :staff AND status <> 'cancelled'"
            " AND start_at < :high AND end_at > :low"
        ),
        {"staff": staff_id, "low": low, "high": high},
    )
    return [Busy(row.start_at, row.end_at) for row in rows]


# Salon ka timezone database se nikalta hai. Salon nahi mila toh LookupError aata hai,
# jisko API 404 (not found) bana dega.
def _zone_name(conn: Connection, salon_id: int) -> str:
    zone = conn.execute(
        text("SELECT timezone FROM salons WHERE id = :salon"), {"salon": salon_id}
    ).scalar_one_or_none()
    if zone is None:
        raise LookupError("salon not found")
    return zone


def _staff_day(  # Check karta hai ki particular staff member kisi particular date
    # par kaam kar raha hai ya nahi.
    conn: Connection,
    salon_id: int,
    staff_id: int,
    day: date,
    zone_name: str,
) -> tuple[Rules, list[Busy]] | None:
    """Hours and breaks for one staff member on one day, or None if they do not work."""
    params = {"salon": salon_id, "staff": staff_id, "day": day, "weekday": day.weekday()}
    day_off = conn.execute(
        text("SELECT 1 FROM days_off WHERE salon_id = :salon AND staff_id = :staff AND day = :day"),
        params,
    ).first()
    hours = conn.execute(
        text(
            "SELECT opens, closes FROM staff_hours"
            " WHERE salon_id = :salon AND staff_id = :staff AND weekday = :weekday"
        ),
        params,
    ).first()
    if day_off or hours is None:
        return None
    zone = ZoneInfo(zone_name)
    breaks = [
        Busy(datetime.combine(day, row.starts, zone), datetime.combine(day, row.ends, zone))
        for row in conn.execute(
            text(
                "SELECT starts, ends FROM staff_breaks"
                " WHERE salon_id = :salon AND staff_id = :staff AND weekday = :weekday"
            ),
            params,
        )
    ]  # Hours aur breaks ko Rules aur Busy objects mein convert karta hai.
    return Rules(opens=hours.opens, closes=hours.closes, timezone=zone_name), breaks


def available_slots(  # Customer ko available appointment slots provide karta hai.
    conn: Connection,  # jaise Function check karega ki 30-minute
    *,  # Haircut ke liye kaunse slots available hain.
    salon_id: int,
    staff_id: int,
    service_id: int,
    day: date,
    now: datetime | None = None,
) -> list[datetime]:
    duration = _duration(conn, salon_id, service_id)  # Service duration fetch karta hai.
    zone_name = _zone_name(conn, salon_id)  # Salon timezone fetch karta hai.
    # _staff_day() se staff ke actual working hours aur breaks leta hai.
    working = _staff_day(conn, salon_id, staff_id, day, zone_name)
    if working is None:
        return []
    rules, breaks = working
    low = datetime.combine(day - timedelta(days=1), time.min, UTC)
    busy = _busy(conn, staff_id, low, low + timedelta(days=3))
    return free_slots(day, duration, bookings=busy, breaks=breaks, rules=rules, now=now)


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
        # A savepoint: if the insert fails, only this step is undone,
        #  not the whole transaction.
        with conn.begin_nested():
            return conn.execute(
                text(
                    "INSERT INTO appointments"
                    " (salon_id, staff_id, service_id, customer_id, start_at, end_at)"
                    " VALUES (:salon, :staff, :service, :customer, :start, :end)"
                    " RETURNING id"  # Ye RETURNING id se newly created appointment
                    # ki ID return karta hai.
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
        raise  # Agar database overlap detect karta hai, toh function SlotTaken raise karta hai.


def book_appointment(
    conn: Connection,
    *,
    salon_id: int,
    staff_id: int,
    service_id: int,
    customer_id: int,
    start_at: datetime,
    now: datetime | None = None,
) -> int:
    if start_at.tzinfo is None:  # Check karta hai ki start_at mein timezone included hai.
        raise ValueError("start_at must include a timezone")
    duration = _duration(conn, salon_id, service_id)  # _duration() se service duration leta hai.
    zone_name = _zone_name(conn, salon_id)
    # Requested time ko salon ke local date mein convert karta hai.
    day = start_at.astimezone(ZoneInfo(zone_name)).date()
    working = _staff_day(conn, salon_id, staff_id, day, zone_name)
    # _staff_day() se working hours aur breaks fetch karta hai.
    if working is None:
        raise NotAvailable("not working that day")
    rules, breaks = working
    busy = _busy(conn, staff_id, start_at - timedelta(days=1), start_at + timedelta(days=1))
    # _busy() se existing appointments leta hai.
    if not is_free(start_at, duration, bookings=busy, breaks=breaks, rules=rules, now=now):
        raise NotAvailable(
            "that time cannot be booked"
        )  # is_free() se requested time check karta hai.
    return insert_appointment(  # Agar time available hai, toh insert_appointment() call karta hai.
        conn,
        salon_id=salon_id,
        staff_id=staff_id,
        service_id=service_id,
        customer_id=customer_id,
        start_at=start_at,
        end_at=start_at + duration,
    )


def cancel_appointment(conn: Connection, *, salon_id: int, appointment_id: int) -> bool:
    # Ye appointment delete nahi karta, sirf uska status change karta hai.
    """True if a booked appointment was cancelled. Cancellation-window rules come later."""
    result = conn.execute(
        text(
            "UPDATE appointments SET status = 'cancelled'"
            " WHERE id = :id AND salon_id = :salon AND status = 'booked'"
        ),
        {"id": appointment_id, "salon": salon_id},
    )
    return result.rowcount == 1
