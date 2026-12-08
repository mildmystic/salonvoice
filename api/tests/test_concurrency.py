"""Live concurrency test: do log ek hi slot ek saath book karein, sirf ek jeetna chahiye.

Ye chalti hui API (sv up) par asli HTTP calls karta hai, isliye sirf
 RUN_LIVE_TESTS=1 par chalta hai.
"""

import os
import threading
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_TESTS") != "1", reason="needs the running API (set RUN_LIVE_TESTS=1)"
)

BASE = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


# Setting pehle environment se, nahi mili toh project root ki .env file se padhta hai.
def _env(name: str) -> str:
    if os.getenv(name):
        return os.environ[name]
    env_file = Path(__file__).resolve().parents[2] / ".env"
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip('"')
    raise RuntimeError(f"{name} is not set in the environment or .env")


# Chalti hui API ke liye ek client (salon ka URL aur API key ke saath).
@pytest.fixture
def api():
    salon_id = _env("SALON_ID")
    headers = {"X-API-Key": _env("API_KEY")}
    with httpx.Client(base_url=f"{BASE}/salons/{salon_id}", headers=headers, timeout=10) as client:
        yield client


# Aane wale dinon mein pehla khaali slot dhundta hai (7 din baad se, taaki cancel window na aaye).
def find_slot(api: httpx.Client) -> tuple[int, int, str]:
    staff_id = api.get("/staff").json()[0]["id"]
    service_id = api.get("/services").json()[0]["id"]
    for ahead in range(7, 40):
        day = (date.today() + timedelta(days=ahead)).isoformat()
        params = {"staff_id": staff_id, "service_id": service_id, "day": day}
        slots = api.get("/availability", params=params).json()["slots"]
        if slots:
            return staff_id, service_id, slots[len(slots) // 2]
    pytest.skip("no free slot found in the next 40 days")


# Do customer, ek hi slot, ek saath (barrier se dono threads ek hi pal par chhutte hain).
# Sahi nateeja: ek booking safal, ek 409. Dono safal hote toh double booking ka bug hota.
def test_two_people_one_slot_only_one_wins(api: httpx.Client) -> None:
    staff_id, service_id, slot = find_slot(api)
    customer_ids = []
    for n in range(2):
        made = api.post("/customers", json={"name": f"Race {n}", "phone": f"+91900000000{n}"})
        customer_ids.append(made.json()["id"])

    barrier = threading.Barrier(2)
    codes: list[int] = []
    created: list[int] = []

    # Har thread apna alag client banata hai, barrier par ruk kar ek saath request bhejta hai.
    def attempt(customer_id: int) -> None:
        with httpx.Client(base_url=str(api.base_url), headers=api.headers, timeout=10) as own:
            payload = {
                "staff_id": staff_id,
                "service_id": service_id,
                "customer_id": customer_id,
                "start_at": slot,
            }
            barrier.wait()
            response = own.post("/appointments", json=payload)
            codes.append(response.status_code)
            if response.status_code < 300:
                created.append(response.json()["appointment_id"])

    threads = [threading.Thread(target=attempt, args=(cid,)) for cid in customer_ids]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(created) == 1, f"expected exactly one booking, got codes {codes}"
        assert codes.count(409) == 1, f"expected exactly one 409, got codes {codes}"
    finally:
        for appointment_id in created:  # jo booking bani use hata do, taaki DB saaf rahe
            api.post(f"/appointments/{appointment_id}/cancel")
