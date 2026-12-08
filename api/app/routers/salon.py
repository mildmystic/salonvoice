"""Salon ke saare HTTP endpoints: services, staff, customers, availability, booking, cancel."""

import os
import re
import secrets
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.db import get_conn
from app.services import booking

# Valid phone: optional + ke baad 7 se 15 digits.
PHONE = re.compile(r"\+?[0-9]{7,15}")


# Phone number se space aur dash hata kar check karta hai ki format sahi hai.
# Galat ho toh ValueError (API ise 422 bana deti hai).
def clean_phone(value: str) -> str:
    value = re.sub(r"[ -]", "", value)
    if not PHONE.fullmatch(value):
        raise ValueError("phone must be 7 to 15 digits, optionally starting with +")
    return value


# Har request ke header "X-API-Key" ko .env wale API_KEY se compare karta hai.
# Key galat ya missing ho toh request yahin ruk jati hai (401).
# compare_digest use karte hain taaki timing se key ka andaza na lag sake.
def require_key(x_api_key: Annotated[str, Header()] = "") -> None:
    expected = os.getenv("API_KEY")
    if not expected:
        raise HTTPException(503, "API_KEY is not configured")
    if not secrets.compare_digest(x_api_key.encode(), expected.encode()):
        raise HTTPException(401, "bad API key")


# Is router ke sab endpoints "/salons/{salon_id}/..." se shuru honge aur sabke liye key chahiye.
router = APIRouter(prefix="/salons/{salon_id}", dependencies=[Depends(require_key)])

# Conn = ek database connection jo FastAPI har request ko khud deta hai.
# scope="function" ka matlab: commit jawab bhejne se PEHLE ho jata hai.
Conn = Annotated[Connection, Depends(get_conn, scope="function")]


# Neeche ke classes batate hain ki API kya data leti hai aur kya wapas deti hai.
# Pydantic galat type ya missing field khud reject kar deta hai.
class ServiceOut(BaseModel):
    id: int
    name: str
    duration_minutes: int
    price_inr: int


class StaffOut(BaseModel):
    id: int
    name: str


class SlotsOut(BaseModel):
    day: date
    slots: list[datetime]


# Naye customer ka data. Phone save hone se pehle clean_phone se check hota hai.
class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str

    @field_validator("phone")
    @classmethod
    def phone_is_valid(cls, value: str) -> str:
        return clean_phone(value)


class CustomerOut(BaseModel):
    id: int
    name: str
    phone: str


# Booking ke liye: kaun sa stylist, kaun si service, kaun sa customer aur kab (timezone ke saath).
class BookingIn(BaseModel):
    staff_id: int
    service_id: int
    customer_id: int
    start_at: datetime


class BookingOut(BaseModel):
    appointment_id: int


# Reschedule ke liye sirf naya time chahiye (timezone ke saath).
class RescheduleIn(BaseModel):
    new_start_at: datetime


# Customer ki aane wali appointments ki list ka format.
class AppointmentOut(BaseModel):
    id: int
    service: str
    staff: str
    start_at: datetime


# Salon ki saari services (naam, time, price) ki list deta hai.
@router.get("/services", response_model=list[ServiceOut])
def list_services(salon_id: int, conn: Conn):
    rows = conn.execute(
        text(
            "SELECT id, name, duration_minutes, price_inr FROM services"
            " WHERE salon_id = :salon ORDER BY id"
        ),
        {"salon": salon_id},
    ).mappings()
    return [dict(row) for row in rows]


# Salon ke saare stylists ki list deta hai.
@router.get("/staff", response_model=list[StaffOut])
def list_staff(salon_id: int, conn: Conn):
    rows = conn.execute(
        text("SELECT id, name FROM staff WHERE salon_id = :salon ORDER BY id"),
        {"salon": salon_id},
    ).mappings()
    return [dict(row) for row in rows]


# Phone number se customer dhundta hai. Bot call aate hi isse caller ko pehchanega.
# Nahi mila toh 404.
@router.get("/customers/lookup", response_model=CustomerOut)
def lookup_customer(salon_id: int, conn: Conn, phone: str):
    try:
        phone = clean_phone(phone)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    row = (
        conn.execute(
            text(
                "SELECT id, name, phone FROM customers WHERE salon_id = :salon AND phone = :phone"
            ),
            {"salon": salon_id, "phone": phone},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "customer not found")
    return dict(row)


# Naya customer banata hai. Agar isi phone ka customer pehle se hai toh wahi wapas deta hai
# (ON CONFLICT ... DO UPDATE ek no-op hai, bas existing row return karwane ke liye).
@router.post("/customers", response_model=CustomerOut)
def create_customer(salon_id: int, body: CustomerIn, conn: Conn):
    try:
        row = (
            conn.execute(
                text(
                    "INSERT INTO customers (salon_id, name, phone) VALUES (:salon, :name, :phone)"
                    " ON CONFLICT (salon_id, phone) DO UPDATE SET name = customers.name"
                    " RETURNING id, name, phone"
                ),
                {"salon": salon_id, "name": body.name, "phone": body.phone},
            )
            .mappings()
            .one()
        )
    except IntegrityError as error:
        # Salon hi exist nahi karta toh foreign key fail hoti hai.
        raise HTTPException(404, "salon not found") from error
    return dict(row)


# Ek din ke khaali slots deta hai. Asli kaam booking.available_slots karta hai,
# ye function sirf use call karke errors ko HTTP codes mein badalta hai.
@router.get("/availability", response_model=SlotsOut)
def availability(salon_id: int, conn: Conn, staff_id: int, service_id: int, day: date):
    try:
        slots = booking.available_slots(
            conn,
            salon_id=salon_id,
            staff_id=staff_id,
            service_id=service_id,
            day=day,
            now=datetime.now(UTC),  # abhi se pehle ke slots nahi dikhane
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    return {"day": day, "slots": slots}


# Appointment book karta hai. Errors ka matlab:
# 404 = service/salon nahi mila, 422 = time mein timezone nahi,
# 409 = time book nahi ho sakta ya abhi kisi aur ne le liya, 400 = galat staff/customer id.
@router.post("/appointments", response_model=BookingOut, status_code=201)
def book(salon_id: int, body: BookingIn, conn: Conn):
    try:
        appointment_id = booking.book_appointment(
            conn, salon_id=salon_id, **body.model_dump(), now=datetime.now(UTC)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except booking.NotAvailable as error:
        raise HTTPException(409, "That time cannot be booked.") from error
    except booking.SlotTaken as error:
        raise HTTPException(409, "That time was just taken.") from error
    except IntegrityError as error:
        raise HTTPException(400, "Unknown staff, service or customer.") from error
    return {"appointment_id": appointment_id}


# Appointment cancel karta hai. Window nikal chuki ho toh 409, id galat ho toh 404.
@router.post("/appointments/{appointment_id}/cancel")
def cancel(salon_id: int, appointment_id: int, conn: Conn):
    try:
        cancelled = booking.cancel_appointment(
            conn, salon_id=salon_id, appointment_id=appointment_id, now=datetime.now(UTC)
        )
    except booking.TooLate as error:
        raise HTTPException(409, str(error)) from error
    if not cancelled:
        raise HTTPException(404, "No active appointment with that id.")
    return {"cancelled": True}


# Appointment ka time badalta hai. 404 = appointment nahi mili, 422 = timezone nahi hai,
# 409 = naya time nahi mil sakta, abhi kisi ne le liya, ya window nikal chuki hai.
@router.post("/appointments/{appointment_id}/reschedule")
def reschedule(salon_id: int, appointment_id: int, body: RescheduleIn, conn: Conn):
    try:
        booking.reschedule_appointment(
            conn,
            salon_id=salon_id,
            appointment_id=appointment_id,
            new_start_at=body.new_start_at,
            now=datetime.now(UTC),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except booking.TooLate as error:
        raise HTTPException(409, str(error)) from error
    except booking.NotAvailable as error:
        raise HTTPException(409, "That time cannot be booked.") from error
    except booking.SlotTaken as error:
        raise HTTPException(409, "That time was just taken.") from error
    return {"rescheduled": True}


# Phone number ki aane wali appointments (abhi ke baad ki, cancel nahi hui) deta hai.
# Bot isse caller ki appointment dhundta hai aur cancel/reschedule se pehle owner check karta hai.
@router.get("/appointments/upcoming", response_model=list[AppointmentOut])
def upcoming_appointments(salon_id: int, conn: Conn, phone: str):
    try:
        phone = clean_phone(phone)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    rows = conn.execute(
        text(
            "SELECT a.id, sv.name AS service, st.name AS staff, a.start_at"
            " FROM appointments a"
            " JOIN customers c ON c.id = a.customer_id AND c.salon_id = a.salon_id"
            " JOIN services sv ON sv.id = a.service_id"
            " JOIN staff st ON st.id = a.staff_id"
            " WHERE a.salon_id = :salon AND c.phone = :phone"
            " AND a.status = 'booked' AND a.start_at > :now"
            " ORDER BY a.start_at LIMIT 10"
        ),
        {"salon": salon_id, "phone": phone, "now": datetime.now(UTC)},
    ).mappings()
    return [dict(row) for row in rows]
