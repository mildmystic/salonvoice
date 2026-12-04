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


# Appointment ke start time ke bahut paas hone ki wajah se cancel ya reschedule nahi ho sakta.
class TooLate(Exception):
    """Cancellation window nikal chuki hai."""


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


# Stylist ki maujooda (cancelled ke alawa) appointments nikalta hai.
# exclude_id wali appointment ko chhod deta hai, taaki reschedule karte waqt
# appointment apne hi purane time se na takraye.
def _busy(
    conn: Connection, staff_id: int, low: datetime, high: datetime, exclude_id: int | None = None
) -> list[Busy]:
    rows = conn.execute(
        text(
            "SELECT start_at, end_at FROM appointments"
            " WHERE staff_id = :staff AND status <> 'cancelled'"
            " AND start_at < :high AND end_at > :low"
            " AND (CAST(:exclude AS BIGINT) IS NULL OR id <> :exclude)"
        ),
        {"staff": staff_id, "low": low, "high": high, "exclude": exclude_id},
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


# Check karta hai ki appointment start hone mein abhi window se zyada time bacha hai.
# now = None ho toh check chhod deta hai (sirf tests ke liye). Nahi toh TooLate raise karta hai.
def _check_window(start_at: datetime, window_hours: int, now: datetime | None) -> None:
    if now is not None and start_at - now < timedelta(hours=window_hours):
        raise TooLate(f"Changes need at least {window_hours} hours notice.")


# Appointment cancel karta hai (row delete nahi hoti, sirf status badalta hai).
# True = cancel ho gayi, False = aisi koi active appointment nahi mili.
# FOR UPDATE row ko lock karta hai, taaki same waqt par koi aur ise na badal de.
def cancel_appointment(
    conn: Connection, *, salon_id: int, appointment_id: int, now: datetime | None = None
) -> bool:
    row = conn.execute(
        text(
            "SELECT a.start_at, sa.cancel_window_hours FROM appointments a"
            " JOIN salons sa ON sa.id = a.salon_id"
            " WHERE a.id = :id AND a.salon_id = :salon AND a.status = 'booked'"
            " FOR UPDATE OF a"
        ),
        {"id": appointment_id, "salon": salon_id},
    ).first()
    if row is None:
        return False
    _check_window(row.start_at, row.cancel_window_hours, now)
    conn.execute(
        text("UPDATE appointments SET status = 'cancelled' WHERE id = :id"),
        {"id": appointment_id},
    )
    return True


# Appointment ko naye time par le jata hai (stylist aur service wahi rehte hain).
# Pehle purane time ki window check hoti hai, phir naye time par saare rules
# (working hours, break, gap) wahi lagte hain jo booking par lagte hain.
def reschedule_appointment(
    conn: Connection,
    *,
    salon_id: int,
    appointment_id: int,
    new_start_at: datetime,
    now: datetime | None = None,
) -> None:
    if new_start_at.tzinfo is None:
        raise ValueError("new_start_at must include a timezone")
    row = conn.execute(
        text(
            "SELECT a.staff_id, a.start_at, sa.cancel_window_hours, sv.duration_minutes"
            " FROM appointments a"
            " JOIN salons sa ON sa.id = a.salon_id"
            " JOIN services sv ON sv.id = a.service_id"
            " WHERE a.id = :id AND a.salon_id = :salon AND a.status = 'booked'"
            " FOR UPDATE OF a"
        ),
        {"id": appointment_id, "salon": salon_id},
    ).first()
    if row is None:
        raise LookupError("appointment not found")
    _check_window(row.start_at, row.cancel_window_hours, now)

    duration = timedelta(minutes=row.duration_minutes)
    zone_name = _zone_name(conn, salon_id)
    day = new_start_at.astimezone(ZoneInfo(zone_name)).date()
    working = _staff_day(conn, salon_id, row.staff_id, day, zone_name)
    if working is None:
        raise NotAvailable("not working that day")
    rules, breaks = working
    # exclude_id: khud ki appointment ko busy mein nahi ginte.
    busy = _busy(
        conn,
        row.staff_id,
        new_start_at - timedelta(days=1),
        new_start_at + timedelta(days=1),
        exclude_id=appointment_id,
    )
    if not is_free(new_start_at, duration, bookings=busy, breaks=breaks, rules=rules, now=now):
        raise NotAvailable("that time cannot be booked")
    try:
        # Savepoint: update fail ho toh sirf ye step undo hota hai.
        with conn.begin_nested():
            conn.execute(
                text(
                    "UPDATE appointments SET start_at = :start, end_at = :end"
                    " WHERE id = :id AND salon_id = :salon"
                ),
                {
                    "start": new_start_at,
                    "end": new_start_at + duration,
                    "id": appointment_id,
                    "salon": salon_id,
                },
            )
    except IntegrityError as error:
        # Database ka overlap rule (no_double_booking) last safety net hai.
        if "no_double_booking" in str(error):
            raise SlotTaken("that time was just taken") from error
        raise
