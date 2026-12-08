import asyncio

import httpx
import pytest

from salon.api_client import ApiError, SalonApi
from salon.tools import SalonTools, _clean_phone, _says_yes, guarded

PHONE = "+919876543210"
HAIRCUT_AT_TEN = {
    "id": 7,
    "service": "Haircut",
    "staff": "Asha",
    "start_at": "2030-12-10T10:00:00+05:30",
}


# Asli API ki jagah nakli API: jawab pehle se tay hain aur jo calls hui unhe yaad rakhti hai.
class FakeApi:
    def __init__(self) -> None:
        self.full_staff: set[int] = set()
        self.mine: list[dict] = []
        self.booked: list[tuple] = []
        self.moved: list[tuple] = []
        self.cancels: list[int] = []
        self.phones: list[str] = []

    async def services(self):
        return [
            {"id": 1, "name": "Haircut", "duration_minutes": 30, "price_inr": 300},
            {"id": 2, "name": "Facial", "duration_minutes": 60, "price_inr": 900},
        ]

    async def staff(self):
        return [{"id": 10, "name": "Asha"}, {"id": 11, "name": "Ravi"}]

    async def availability(self, staff_id, service_id, day):
        times = {10: ["10:00", "10:15", "10:30", "15:00"], 11: ["10:15"]}[staff_id]
        return {"day": day, "slots": [f"{day}T{t}:00+05:30" for t in times]}

    async def customer(self, name, phone):
        self.phones.append(phone)
        return {"id": 5, "name": name, "phone": phone}

    async def book(self, staff_id, service_id, customer_id, start_at):
        if staff_id in self.full_staff:
            raise ApiError(409, "That time cannot be booked.")
        self.booked.append((staff_id, service_id, customer_id, start_at))
        return {"appointment_id": 99}

    async def upcoming(self, phone):
        return self.mine

    async def reschedule(self, appointment_id, new_start_at):
        self.moved.append((appointment_id, new_start_at))
        return {"rescheduled": True}

    async def cancel(self, appointment_id):
        self.cancels.append(appointment_id)
        return {"cancelled": True}


# Chhota helper: async kaam ko sync test mein chalata hai.
def run(work):
    return asyncio.run(work)


# Asli call ka tareeka: pehle read-back (confirmed=False), phir caller bolta hai, phir confirmed.
# confirmed hamesha method ka aakhri argument hota hai.
def run_confirmed(tools, name, *args, reply="Yes."):
    method = getattr(tools, name)
    run(guarded(method(*args, False)))
    tools.user_spoke(reply)
    return run(guarded(method(*args, True)))


# Do stylists ke times ek saath jud kar ranges banne chahiye (weekday ke saath).
def test_availability_is_merged_into_ranges() -> None:
    tools = SalonTools(FakeApi(), "Asia/Kolkata")

    result = run(guarded(tools.check_availability("haircut", "2030-12-10", "")))

    assert result["free_start_times"] == [
        {"from": "10:00", "to": "10:30"},
        {"from": "15:00", "to": "15:00"},
    ]
    assert result["weekday"] == "Tuesday"


# Galat service ka naam dene par bot ko sahi naamon ki list milni chahiye.
def test_unknown_service_lists_the_real_ones() -> None:
    tools = SalonTools(FakeApi(), "Asia/Kolkata")

    result = run(guarded(tools.check_availability("massage", "2030-12-10", "")))

    assert "Haircut" in result["error"]


# Asli bug (call log se): LLM ne apne sawal ka jawab khud "Yes." likha aur seedha confirmed=True
# bheja. Caller ne kuch bola hi nahi, isliye booking nahi honi chahiye.
def test_llm_cannot_confirm_without_a_caller_reply() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    result = run(guarded(tools.book("Haircut", "2030-12-10", "17:10", "Meera", PHONE, "", True)))

    assert "Not confirmed" in result["error"]
    assert api.booked == []


# Bina confirm ke booking par bot ko exact details milni chahiye aur booking nahi honi chahiye.
def test_unconfirmed_booking_returns_details_to_read_back() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    result = run(guarded(tools.book("Haircut", "2030-12-10", "17:10", "Meera", PHONE, "", False)))

    assert "Not confirmed" in result["error"]
    assert result["read_back"]["date"] == "2030-12-10"
    assert result["read_back"]["weekday"] == "Tuesday"
    assert result["read_back"]["spoken_time"] == "5:10 PM"
    assert "9 8 7 6 5 4 3 2 1 0" in result["read_back"]["phone_digits"]
    assert api.booked == []


# Read-back, caller ki haan, phir confirmed: tab booking hoti hai.
# Time salon ke timezone (+05:30) ke saath API ko jana chahiye.
def test_booking_after_read_back_and_yes_sends_local_time() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "book", "Haircut", "2030-12-10", "17:10", "Meera", PHONE, "")

    assert result["booked"] is True
    assert result["weekday"] == "Tuesday"
    assert result["spoken_time"] == "5:10 PM"
    assert api.booked[0][3] == "2030-12-10T17:10:00+05:30"


# Caller ne read-back ke baad "no" kaha, phir bhi LLM ne confirmed=True bheja: booking nahi.
def test_a_no_from_the_caller_blocks_the_booking() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(
        tools, "book", "Haircut", "2030-12-10", "17:10", "Meera", PHONE, "", reply="No, wait."
    )

    assert "Not confirmed" in result["error"]
    assert api.booked == []


# Read-back 17:10 ka hua, caller ne haan kaha, par LLM ne 18:00 book karna chaha: nahi hona chahiye.
def test_changed_details_need_a_new_read_back() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")
    run(guarded(tools.book("Haircut", "2030-12-10", "17:10", "Meera", PHONE, "", False)))
    tools.user_spoke("Yes.")

    result = run(guarded(tools.book("Haircut", "2030-12-10", "18:00", "Meera", PHONE, "", True)))

    assert "Not confirmed" in result["error"]
    assert api.booked == []


# Pehla stylist busy ho toh bot dusre stylist ko try kare.
def test_booking_tries_the_next_stylist() -> None:
    api = FakeApi()
    api.full_staff = {10}
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "book", "Haircut", "2030-12-10", "10:15", "Meera", PHONE, "")

    assert result["stylist"] == "Ravi"
    assert api.booked[0][0] == 11


# Sab stylists busy hon toh saaf error milna chahiye.
def test_booking_fails_when_everyone_is_busy() -> None:
    api = FakeApi()
    api.full_staff = {10, 11}
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "book", "Haircut", "2030-12-10", "10:15", "Meera", PHONE, "")

    assert "not available" in result["error"]


# "5:10 PM" jaisa time galat format hai, isliye samjhane wala error aana chahiye.
def test_bad_time_format_is_explained() -> None:
    tools = SalonTools(FakeApi(), "Asia/Kolkata")

    result = run(guarded(tools.book("Haircut", "2030-12-10", "5:10 PM", "M", PHONE, "", True)))

    assert "24-hour" in result["error"]


# Kisi aur ki appointment cancel karne ki koshish rok di jaye.
def test_cancel_of_someone_elses_appointment_is_refused() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "cancel", 8, PHONE)

    assert "not under this phone" in result["error"]
    assert api.cancels == []


# Apni appointment: read-back, haan, phir cancel. Jawab mein details aani chahiye (bot bolega).
def test_cancel_of_own_appointment_works() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "cancel", 7, PHONE)

    assert result["cancelled"] is True
    assert result["time"] == "10:00"
    assert api.cancels == [7]


# Bina confirm ke cancel par asli appointment ki details milni chahiye, cancel nahi hona chahiye.
def test_unconfirmed_cancel_shows_the_real_appointment() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run(guarded(tools.cancel(7, PHONE, False)))

    assert result["read_back"]["stylist"] == "Asha"
    assert result["read_back"]["time"] == "10:00"
    assert api.cancels == []


# Reschedule ke baad jawab mein poori nayi details (weekday ke saath) aani chahiye.
def test_reschedule_after_yes_returns_full_details() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "reschedule", 7, PHONE, "2030-12-11", "14:00")

    assert result["rescheduled"] is True
    assert result["weekday"] == "Wednesday"
    assert result["stylist"] == "Asha"
    assert api.moved == [(7, "2030-12-11T14:00:00+05:30")]


# Kisi aur ki appointment reschedule karne ki koshish rok di jaye.
def test_reschedule_of_someone_elses_appointment_is_refused() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run_confirmed(tools, "reschedule", 8, PHONE, "2030-12-11", "14:00")

    assert "not under this phone" in result["error"]
    assert api.moved == []


# Confirm karne se pehle bot ko purana aur naya time batana chahiye.
def test_unconfirmed_reschedule_shows_current_and_new_time() -> None:
    api = FakeApi()
    api.mine = [HAIRCUT_AT_TEN]
    tools = SalonTools(api, "Asia/Kolkata")

    result = run(guarded(tools.reschedule(7, PHONE, "2030-12-11", "14:00", False)))

    assert result["read_back"]["current"]["time"] == "10:00"
    assert result["read_back"]["new_time"] == "14:00"
    assert api.moved == []


# Asli bug (call log se): LLM ne 10 digit ki jagah 11 digit bheje. Pehli hi call par error aani
# chahiye (read-back se pehle), taaki bot caller se number dobara poochhe.
def test_eleven_digit_phone_is_rejected_before_the_read_back() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    result = run(
        guarded(tools.book("Haircut", "2030-12-10", "17:10", "Arman", "79864653257", "", False))
    )

    assert "11 digits" in result["error"]
    assert "read_back" not in result
    assert api.booked == []


# Spaces wala 10 digit number "+91..." mein badalkar API ko jana chahiye.
def test_phone_is_normalised_before_it_reaches_the_api() -> None:
    api = FakeApi()
    tools = SalonTools(api, "Asia/Kolkata")

    run_confirmed(tools, "book", "Haircut", "2030-12-10", "17:10", "Meera", "98765 43210", "")

    assert api.phones == ["+919876543210"]


# Alag alag likhe hue sahi numbers ek hi form mein aane chahiye, galat wale error dein.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("98765 43210", "+919876543210"),
        ("+91 98765-43210", "+919876543210"),
        ("09876543210", "+919876543210"),
        ("79864653257", None),
        ("1234567890", None),
        ("98765", None),
    ],
)
def test_clean_phone(raw: str, expected: str | None) -> None:
    if expected is None:
        with pytest.raises(ValueError):
            _clean_phone(raw)
    else:
        assert _clean_phone(raw) == expected


# "Haan" jaise shabd pakde jayein, "nahi" jaise shabd par haan na maana jaye.
@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("Yes.", True),
        ("Yeah, go ahead", True),
        ("Haan kar do", True),
        ("Okay", True),
        ("No", False),
        ("No, wait.", False),
        ("Not right, make it six", False),
        ("Umm", False),
        ("", False),
    ],
)
def test_says_yes(words: str, expected: bool) -> None:
    assert _says_yes(words) is expected


# API band ho (network error) toh bot ko crash nahi hona chahiye, bas message milna chahiye.
def test_network_error_becomes_a_message() -> None:
    async def broken():
        raise httpx.ConnectError("down")

    result = run(guarded(broken()))

    assert "not reachable" in result["error"]


# Asli SalonApi: API key header jati hai, sahi URL par, aur error ka message padha jata hai.
def test_api_client_sends_key_and_reads_errors() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers["X-API-Key"]
        seen["path"] = request.url.path
        return httpx.Response(409, json={"detail": "That time was just taken."})

    api = SalonApi("http://api", "secret", 3, transport=httpx.MockTransport(handler))

    async def attempt():
        try:
            await api.book(1, 2, 3, "2030-12-10T10:00:00+05:30")
        finally:
            await api.close()

    with pytest.raises(ApiError) as caught:
        run(attempt())

    assert caught.value.status == 409
    assert caught.value.message == "That time was just taken."
    assert seen == {"key": "secret", "path": "/salons/3/appointments"}
