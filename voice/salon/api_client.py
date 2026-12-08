"""Salon API se baat karne wala chhota client. Bot database ko seedha nahi chhoota."""

import os
from typing import Any, Self

import httpx


# API ne 400 ya usse bada status diya toh ye error banta hai.
# message wahi hota hai jo API ne "detail" mein bheja (bot ise bol sakta hai).
class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class SalonApi:
    # Har request /salons/<id>/... par jati hai aur header mein API key bhejti hai.
    def __init__(
        self,
        base_url: str,
        api_key: str,
        salon_id: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/salons/{salon_id}",
            headers={"X-API-Key": api_key},
            timeout=5.0,
            transport=transport,
        )

    # .env se settings padhkar client banata hai (API_KEY aur SALON_ID zaroori hain).
    @classmethod
    def from_env(cls) -> Self:
        return cls(
            os.getenv("API_BASE_URL", "http://127.0.0.1:8000"),
            os.environ["API_KEY"],
            int(os.environ["SALON_ID"]),
        )

    # Ek request bhejta hai. Error status par ApiError, nahi toh JSON jawab deta hai.
    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._client.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get("detail") if isinstance(body, dict) else None
            message = detail if isinstance(detail, str) else "The request was not accepted."
            raise ApiError(response.status_code, message)
        return response.json()

    # Salon ki services (id, name, duration_minutes, price_inr).
    async def services(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/services")

    # Salon ke stylists (id, name).
    async def staff(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/staff")

    # Ek stylist ke liye ek din ke khaali slots. day = "YYYY-MM-DD".
    async def availability(self, staff_id: int, service_id: int, day: str) -> dict[str, Any]:
        params = {"staff_id": staff_id, "service_id": service_id, "day": day}
        return await self._call("GET", "/availability", params=params)

    # Customer banata hai ya phone se purana wapas deta hai.
    async def customer(self, name: str, phone: str) -> dict[str, Any]:
        return await self._call("POST", "/customers", json={"name": name, "phone": phone})

    # Appointment book karta hai. start_at timezone ke saath hona chahiye.
    async def book(
        self, staff_id: int, service_id: int, customer_id: int, start_at: str
    ) -> dict[str, Any]:
        payload = {
            "staff_id": staff_id,
            "service_id": service_id,
            "customer_id": customer_id,
            "start_at": start_at,
        }
        return await self._call("POST", "/appointments", json=payload)

    # Phone number ki aane wali appointments.
    async def upcoming(self, phone: str) -> list[dict[str, Any]]:
        return await self._call("GET", "/appointments/upcoming", params={"phone": phone})

    # Appointment ka time badalta hai.
    async def reschedule(self, appointment_id: int, new_start_at: str) -> dict[str, Any]:
        path = f"/appointments/{appointment_id}/reschedule"
        return await self._call("POST", path, json={"new_start_at": new_start_at})

    # Appointment cancel karta hai.
    async def cancel(self, appointment_id: int) -> dict[str, Any]:
        return await self._call("POST", f"/appointments/{appointment_id}/cancel")

    # Kaam khatam hone par connection band karta hai.
    async def close(self) -> None:
        await self._client.aclose()
