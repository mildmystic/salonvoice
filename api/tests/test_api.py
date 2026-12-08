import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import get_conn
from app.main import app

# 2030 isliye: kal ko aaj ki date nikal jaye toh test "past time" ki wajah se fail na ho.
DAY = "2030-12-10"
START = f"{DAY}T12:10:00+05:30"


# Test client banata hai. API asli database ki jagah test wala connection use karti hai,
# jo test khatam hone par rollback ho jata hai (koi data bacha nahi rehta).
@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("API_KEY", "test-key")
    app.dependency_overrides[get_conn] = lambda: db
    with TestClient(app, headers={"X-API-Key": "test-key"}) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# Har test ke liye salon ka URL ka shuruaati hissa, jaise /salons/12
@pytest.fixture
def base(ids) -> str:
    return f"/salons/{ids['salon_id']}"


# Booking request ka JSON body banata hai. start badal sakte ho.
def body(ids, start: str = START) -> dict:
    return {
        "staff_id": ids["staff_id"],
        "service_id": ids["service_id"],
        "customer_id": ids["customer_id"],
        "start_at": start,
    }


# DAY ke khaali slots ko "HH:MM" strings ki list mein deta hai.
def slot_times(client, base, ids) -> list[str]:
    response = client.get(
        f"{base}/availability",
        params={"staff_id": ids["staff_id"], "service_id": ids["service_id"], "day": DAY},
    )
    assert response.status_code == 200
    return [slot[11:16] for slot in response.json()["slots"]]  # "2030-12-10T11:30:00+05:30"


# Galat API key bhejne par 401 aana chahiye.
def test_wrong_api_key_is_rejected(client, base) -> None:
    response = client.get(f"{base}/services", headers={"X-API-Key": "wrong"})

    assert response.status_code == 401


# Services ki list mein Haircut dikhna chahiye.
def test_services_are_listed(client, base) -> None:
    response = client.get(f"{base}/services")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Haircut"


# Booking ke baad us time ke aas-paas ke slots (10 minute gap ke saath) gayab ho jane chahiye.
def test_booking_removes_the_time_from_availability(client, base, ids) -> None:
    assert client.post(f"{base}/appointments", json=body(ids)).status_code == 201

    times = slot_times(client, base, ids)
    assert "11:30" in times
    assert "12:00" not in times
    assert "12:45" not in times
    assert "13:00" in times


# Wahi time dobara book karne par 409 (conflict) milna chahiye.
def test_same_time_twice_returns_409(client, base, ids) -> None:
    client.post(f"{base}/appointments", json=body(ids))

    assert client.post(f"{base}/appointments", json=body(ids)).status_code == 409


# Time mein timezone nahi hai toh 422 (galat input).
def test_time_without_timezone_returns_422(client, base, ids) -> None:
    response = client.post(f"{base}/appointments", json=body(ids, f"{DAY}T12:10:00"))

    assert response.status_code == 422


# Pehla cancel chalna chahiye (200), doosra 404 kyunki ab wo active nahi hai.
def test_cancel_then_cancel_again(client, base, ids) -> None:
    created = client.post(f"{base}/appointments", json=body(ids)).json()["appointment_id"]

    assert client.post(f"{base}/appointments/{created}/cancel").status_code == 200
    assert client.post(f"{base}/appointments/{created}/cancel").status_code == 404


# Ek phone ka ek hi customer banta hai, space wala aur bina space wala number same maana jata hai.
def test_customer_is_created_once_per_phone(client, base) -> None:
    first = client.post(f"{base}/customers", json={"name": "Meera", "phone": "+91 98765 43210"})
    second = client.post(f"{base}/customers", json={"name": "Other", "phone": "+919876543210"})

    assert first.json()["phone"] == "+919876543210"
    assert second.json()["id"] == first.json()["id"]
    found = client.get(f"{base}/customers/lookup", params={"phone": "+919876543210"})
    assert found.json()["name"] == "Meera"


# Jo number database mein nahi hai uska lookup 404 dega.
def test_unknown_customer_lookup_returns_404(client, base) -> None:
    response = client.get(f"{base}/customers/lookup", params={"phone": "+911111111111"})

    assert response.status_code == 404


# Salon id 0 exist nahi karta, isliye 404.
def test_unknown_salon_returns_404(client, ids) -> None:
    response = client.get(
        "/salons/0/availability",
        params={"staff_id": ids["staff_id"], "service_id": ids["service_id"], "day": DAY},
    )

    assert response.status_code == 404


# Customer ID galat (0) hone par booking reject honi chahiye aur API 400 return karegi.
def test_booking_with_unknown_customer_returns_400(client, base, ids) -> None:
    response = client.post(
        f"{base}/appointments",
        json=body(ids) | {"customer_id": 0},
    )

    assert response.status_code == 400


# Reschedule ke baad purana slot khaali dikhna chahiye aur naya bhara hua.
def test_reschedule_moves_the_slot(client, base, ids) -> None:
    created = client.post(f"{base}/appointments", json=body(ids)).json()["appointment_id"]

    response = client.post(
        f"{base}/appointments/{created}/reschedule", json={"new_start_at": f"{DAY}T15:00:00+05:30"}
    )

    assert response.status_code == 200
    times = slot_times(client, base, ids)
    assert "12:00" in times
    assert "15:00" not in times


# Window ko 100000 ghante (lagbhag 11 saal) kar dete hain. Appointment 2030 mein hai jo
# is window ke andar aata hai, isliye cancel aur reschedule dono 409 dene chahiye.
def test_change_inside_window_returns_409(client, base, ids, db) -> None:
    created = client.post(f"{base}/appointments", json=body(ids)).json()["appointment_id"]
    db.execute(
        text("UPDATE salons SET cancel_window_hours = 100000 WHERE id = :id"),
        {"id": ids["salon_id"]},
    )

    assert client.post(f"{base}/appointments/{created}/cancel").status_code == 409
    moved = client.post(
        f"{base}/appointments/{created}/reschedule", json={"new_start_at": f"{DAY}T15:00:00+05:30"}
    )
    assert moved.status_code == 409

    # Jo appointment exist nahi karti, use reschedule karne par API 404 return karegi.


def test_reschedule_unknown_appointment_returns_404(client, base, ids) -> None:
    response = client.post(
        f"{base}/appointments/0/reschedule",
        json={"new_start_at": f"{DAY}T15:00:00+05:30"},
    )

    assert response.status_code == 404


# Booking ke baad us phone number ki upcoming list mein wahi appointment dikhni chahiye.
def test_upcoming_lists_my_appointments(client, base, ids) -> None:
    customer = client.post(f"{base}/customers", json={"name": "Meera", "phone": "+919876543210"})
    payload = {**body(ids), "customer_id": customer.json()["id"]}
    created = client.post(f"{base}/appointments", json=payload).json()["appointment_id"]

    response = client.get(f"{base}/appointments/upcoming", params={"phone": "+919876543210"})

    assert [row["id"] for row in response.json()] == [created]
    assert response.json()[0]["service"] == "Haircut"


# Jis phone number par koi booking nahi hai, uski upcoming list empty honi chahiye.
def test_upcoming_for_another_phone_is_empty(client, base) -> None:
    response = client.get(
        f"{base}/appointments/upcoming",
        params={"phone": "+919999999999"},
    )

    assert response.status_code == 200
    assert response.json() == []
