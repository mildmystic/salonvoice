"""Bot ke tools ka asli logic.

LLM sirf naam, date aur time bolta hai. Ids, timezone, API calls aur "kya caller ne sach mein
haan bola" ka faisla yahan hota hai, taaki LLM galti se (ya apne aap) kuch na kar sake.
"""

import re
from collections.abc import Awaitable
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from salon.api_client import ApiError, SalonApi

# API ke slots 15 minute ke gap par milte hain.
STEP_MINUTES = 15
NOT_CONFIRMED = (
    "Not confirmed yet. Read the read_back details to the caller, "
    "then stop and wait for the caller's own yes."
)
# Caller ke "haan" jaise shabd (English aur Hinglish) aur "nahi" jaise shabd.
# fmt: off
YES_WORDS = (
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "correct", "right", "confirm",
    "go ahead", "please do", "do it", "book it", "sounds good", "that works", "perfect",
    "haan", "han", "theek", "thik",
)
# fmt: on
NO_WORDS = ("no", "not", "don't", "dont", "nahi", "nahin", "wait", "stop")
COUNTRY_CODE = "91"  # abhi sirf India ke numbers


# Tool ko chalata hai aur har error ko aisa jawab bana deta hai jo LLM caller ko samjha sake.
# Isse tool kabhi crash nahi hota aur call chalti rehti hai.
async def guarded(work: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        return await work
    except ApiError as error:
        return {"error": error.message}
    except ValueError as error:
        return {"error": str(error)}
    except httpx.HTTPError:
        return {"error": "The booking system is not reachable. Say sorry and offer to retry."}


# "10:15" ko minutes mein badalta hai (615), taaki slots ka gap nap sakein.
def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


# Lagataar (15 minute ke gap wale) times ko ranges mein jodta hai.
# ["10:00","10:15","10:30","15:00"] -> [10:00 se 10:30, 15:00 se 15:00]
def _ranges(times: list[str]) -> list[dict[str, str]]:
    ranges: list[dict[str, str]] = []
    for current in times:
        if ranges and _minutes(current) - _minutes(ranges[-1]["to"]) == STEP_MINUTES:
            ranges[-1]["to"] = current
        else:
            ranges.append({"from": current, "to": current})
    return ranges


# List mein naam se item dhundta hai (capital/small ka farq nahi). Pehle poora naam, phir aadha.
def _match(items: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    wanted = name.strip().lower()
    for item in items:
        if item["name"].lower() == wanted:
            return item
    for item in items:
        if wanted and wanted in item["name"].lower():
            return item
    return None


# Phone number ko saaf karke "+91XXXXXXXXXX" banata hai. LLM kabhi digit chhod deta hai ya jod
# deta hai (jaise 10 ki jagah 11 digit), isliye galat length par error deta hai aur bot ko
# caller se dobara poochna padta hai. Har tool isi saaf form ko use karta hai.
def _clean_phone(raw: str) -> str:
    digits = "".join(char for char in raw if char.isdigit())
    if len(digits) == 12 and digits.startswith(COUNTRY_CODE):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        raise ValueError(
            f"The phone number heard has {len(digits)} digits. An Indian mobile number has"
            " exactly 10 digits and starts with 6, 7, 8 or 9. Ask the caller to say all ten"
            " digits again."
        )
    return f"+{COUNTRY_CODE}{digits}"


# Text mein options ka koi bhi poora shabd hai ya nahi (bade/chhote akshar ka farq nahi).
def _has_word(options: tuple[str, ...], text: str) -> bool:
    return any(re.search(rf"\b{re.escape(word)}\b", text, re.I) for word in options)


# Caller ke bole hue shabdon mein saaf "haan" hai aur "nahi/ruko" jaisa kuch nahi.
def _says_yes(text: str) -> bool:
    return _has_word(YES_WORDS, text) and not _has_word(NO_WORDS, text)


class SalonTools:
    def __init__(self, api: SalonApi, timezone: str) -> None:
        self._api = api
        self._zone = ZoneInfo(timezone)
        self._user_turns = 0  # caller kitni baar bola (bot.py har turn par badhata hai)
        self._last_words = ""  # caller ne aakhri baar kya kaha
        self._asked: dict[tuple, int] = {}  # kaun si baat kis turn par read-back hui

    # Bot.py har baar bulata hai jab caller ka turn khatam ho. Isse code ko pata chalta hai
    # ki read-back ke BAAD caller ne sach mein kuch bola ya nahi.
    def user_spoke(self, words: str) -> None:
        self._user_turns += 1
        self._last_words = words

    # Confirmation ka asli faisla. LLM ka "confirmed=true" akela kaafi nahi hai, kyunki LLM
    # kabhi kabhi apne sawal ka jawab khud likh deta hai ("Yes.") aur seedha tool bula deta hai.
    # Sach mein confirmed tabhi, jab (1) isi baat ka read-back pehle ho chuka ho,
    # (2) uske baad caller bola ho, aur (3) us jawab mein saaf "haan" ho.
    def _confirmed(self, key: tuple, llm_says_yes: bool) -> bool:
        asked_at = self._asked.get(key)
        spoke_after = asked_at is not None and self._user_turns > asked_at
        if llm_says_yes and spoke_after and _says_yes(self._last_words):
            del self._asked[key]
            return True
        if not spoke_after:
            self._asked[key] = self._user_turns  # read-back abhi hua, ab caller ka jawab chahiye
        return False

    # Date/time (salon ke local time mein) ko timezone wale datetime mein badalta hai.
    def _start(self, day_text: str, time_text: str) -> datetime:
        try:
            day = date.fromisoformat(day_text)
            clock = time.fromisoformat(time_text)
        except ValueError as error:
            raise ValueError("Use date as YYYY-MM-DD and time as 24-hour HH:MM.") from error
        return datetime.combine(day, clock, self._zone)

    # API ka time (kisi bhi timezone mein) salon ke local datetime mein badalta hai.
    def _local(self, iso_text: str) -> datetime:
        return datetime.fromisoformat(iso_text).astimezone(self._zone)

    # Service ka naam dhundta hai. Nahi mili toh LLM ko available naam bata deta hai.
    async def _service(self, name: str) -> dict[str, Any]:
        services = await self._api.services()
        found = _match(services, name)
        if found is None:
            names = ", ".join(item["name"] for item in services)
            raise ValueError(f"No service called '{name}'. The salon offers: {names}.")
        return found

    # Stylist dhundta hai. Naam khaali ho toh sab stylists ki list deta hai ("koi bhi chalega").
    async def _staff(self, stylist: str) -> list[dict[str, Any]]:
        people = await self._api.staff()
        if not stylist.strip():
            return people
        found = _match(people, stylist)
        if found is None:
            names = ", ".join(item["name"] for item in people)
            raise ValueError(f"No stylist called '{stylist}'. The stylists are: {names}.")
        return [found]

    # Appointment ko phone number se dhundta hai. Apni nahi hai toh error.
    # Cancel aur reschedule dono isse owner check karte hain aur asli details paate hain.
    async def _owned(self, phone: str, appointment_id: int) -> dict[str, Any]:
        mine = await self._api.upcoming(_clean_phone(phone))
        for row in mine:
            if row["id"] == appointment_id:
                return row
        raise ValueError("That appointment is not under this phone number.")

    # Phone number ko "9 8 7 6..." banata hai, taaki bot digit-by-digit padh sake.
    @staticmethod
    def _digits(phone: str) -> str:
        return " ".join(char for char in phone if char.isdigit())

    # Time ko bolne layak 12-ghante form mein badalta hai ("7:30 PM"). LLM ko 24-ghante se 12-ghante
    # mein badalna padta toh galti hoti (caller ne "seven thirty" kaha, bot ne "one thirty" bola).
    @staticmethod
    def _spoken(moment: datetime) -> str:
        return moment.strftime("%I:%M %p").lstrip("0")

    # Appointment ki jaankari bolne layak form mein (local weekday, date aur time ke saath).
    def _describe(self, row: dict[str, Any]) -> dict[str, Any]:
        local = self._local(row["start_at"])
        return {
            "appointment_id": row["id"],
            "service": row["service"],
            "stylist": row["staff"],
            "weekday": local.strftime("%A"),
            "date": local.date().isoformat(),
            "time": local.strftime("%H:%M"),
            "spoken_time": self._spoken(local),
        }

    # Services ka naam, minutes aur price.
    async def list_services(self) -> dict[str, Any]:
        services = await self._api.services()
        return {
            "services": [
                {"name": s["name"], "minutes": s["duration_minutes"], "price_inr": s["price_inr"]}
                for s in services
            ]
        }

    # Ek din ke khaali start times, sab stylists (ya chuni hui stylist) ke mila kar, ranges mein.
    async def check_availability(self, service: str, day: str, stylist: str) -> dict[str, Any]:
        chosen = await self._service(service)
        people = await self._staff(stylist)
        weekday = self._start(day, "00:00").strftime("%A")  # date galat ho toh yahin error
        times: set[str] = set()
        for person in people:
            data = await self._api.availability(person["id"], chosen["id"], day)
            times.update(self._local(slot).strftime("%H:%M") for slot in data["slots"])
        if not times:
            return {
                "weekday": weekday,
                "date": day,
                "free_start_times": [],
                "message": "No free time on that day.",
            }
        return {
            "service": chosen["name"],
            "weekday": weekday,
            "date": day,
            "free_start_times": _ranges(sorted(times)),
            "note": "Every start time inside a range is free. Say ranges naturally.",
        }

    # Appointment book karta hai. Pehle confirmation ka asli check (code mein), phir booking.
    # Confirm nahi hua toh read-back ki details wapas deta hai.
    # Stylist nahi bataya toh ek ek karke sab ko try karta hai jab tak koi free na mile.
    async def book(
        self,
        service: str,
        day: str,
        at: str,
        customer_name: str,
        phone: str,
        stylist: str,
        confirmed: bool,
    ) -> dict[str, Any]:
        start = self._start(day, at)  # galat format ho toh yahin ValueError aa jata hai
        phone = _clean_phone(phone)  # galat length ho toh yahin ValueError aa jata hai
        key = (
            "book",
            service.strip().lower(),
            day,
            at,
            stylist.strip().lower(),
            phone,
            customer_name.strip().lower(),
        )
        if not self._confirmed(key, confirmed):
            return {
                "error": NOT_CONFIRMED,
                "read_back": {
                    "service": service,
                    "weekday": start.strftime("%A"),
                    "date": day,
                    "time": at,
                    "spoken_time": self._spoken(start),
                    "stylist": stylist or "any available stylist",
                    "name": customer_name,
                    "phone_digits": self._digits(phone[-10:]),  # 91 ke bina, 10 digit
                },
            }
        chosen = await self._service(service)
        people = await self._staff(stylist)
        customer = await self._api.customer(customer_name, phone)
        for person in people:
            try:
                created = await self._api.book(
                    person["id"], chosen["id"], customer["id"], start.isoformat()
                )
            except ApiError as error:
                if error.status == 409:
                    continue  # is stylist ke paas ye time nahi, agle ko try karo
                raise
            return {
                "booked": True,
                "appointment_id": created["appointment_id"],
                "service": chosen["name"],
                "weekday": start.strftime("%A"),
                "date": day,
                "time": at,
                "spoken_time": self._spoken(start),
                "stylist": person["name"],
            }
        return {"error": "That time is not available. Offer to check other times."}

    # Phone number ki aane wali appointments (bolne layak form mein).
    async def list_mine(self, phone: str) -> dict[str, Any]:
        rows = await self._api.upcoming(_clean_phone(phone))
        return {"appointments": [self._describe(row) for row in rows]}

    # Appointment ka time badalta hai. Pehle owner check, phir confirmation ka asli check.
    # Confirm nahi hua toh purani aur nayi details wapas deta hai.
    async def reschedule(
        self, appointment_id: int, phone: str, new_day: str, new_time: str, confirmed: bool
    ) -> dict[str, Any]:
        start = self._start(new_day, new_time)
        row = await self._owned(phone, appointment_id)
        key = ("reschedule", appointment_id, new_day, new_time)
        if not self._confirmed(key, confirmed):
            return {
                "error": NOT_CONFIRMED,
                "read_back": {
                    "current": self._describe(row),
                    "new_weekday": start.strftime("%A"),
                    "new_date": new_day,
                    "new_time": new_time,
                    "new_spoken_time": self._spoken(start),
                },
            }
        await self._api.reschedule(appointment_id, start.isoformat())
        return {
            "rescheduled": True,
            "service": row["service"],
            "stylist": row["staff"],
            "weekday": start.strftime("%A"),
            "date": new_day,
            "time": new_time,
            "spoken_time": self._spoken(start),
        }

    # Appointment cancel karta hai. Owner check ke baad, confirmation ka asli check.
    # Confirm nahi hua toh database ki asli appointment ki details wapas deta hai.
    async def cancel(self, appointment_id: int, phone: str, confirmed: bool) -> dict[str, Any]:
        row = await self._owned(phone, appointment_id)
        if not self._confirmed(("cancel", appointment_id), confirmed):
            return {"error": NOT_CONFIRMED, "read_back": self._describe(row)}
        await self._api.cancel(appointment_id)
        return {"cancelled": True, **self._describe(row)}
