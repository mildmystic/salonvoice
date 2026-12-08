"""Reads and checks agent.yaml."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

REQUIRED = ("salon_name", "greeting", "prompt", "services")
SERVICE_FIELDS = ("name", "duration_minutes", "price_inr")


def load_config(path: Path) -> dict[str, Any]:
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    missing = [key for key in REQUIRED if not config.get(key)]
    if missing:
        raise ValueError(f"agent.yaml is missing: {', '.join(missing)}")
    for service in config["services"]:
        absent = [field for field in SERVICE_FIELDS if field not in service]
        if absent:
            raise ValueError(f"A service in agent.yaml is missing: {', '.join(absent)}")
    return config


# Aane wale 15 din ka calendar ("Wed 2026-12-09, Thu 2026-12-10, ...") banata hai.
# LLM din ginne mein galti karta hai, isliye usse ginna nahi, calendar dekhna hai.
def calendar_text(now: datetime, days: int = 15) -> str:
    return ", ".join(f"{day:%a %Y-%m-%d}" for day in (now + timedelta(n) for n in range(days)))


# Bot ko batane wala poora prompt banata hai: salon ka apna prompt, bolne ke rules,
# tools ke rules, aaj ki date aur calendar.
def system_prompt(config: dict[str, Any], now: datetime | None = None) -> str:
    lines = [
        config["prompt"].strip(),
        "Reply in one or two short spoken sentences.",
        "Ask one question at a time, then stop. Never write the caller's reply yourself.",
        "Say only the words to be spoken aloud. No brackets, notes, markdown or asterisks.",
        "Never use ellipses, filler words or sound effects.",
        "Never invent prices, times or availability. Always use the tools.",
        "To book you need the service, date, time and the caller's name.",
        "The caller's phone number comes from caller ID. Never ask for it or read it out.",
        "When you say a time, use spoken_time from the tool answers, with AM or PM.",
        "To book, reschedule or cancel: first call the tool with confirmed set to false.",
        "Read the read_back details from its answer to the caller, then stop and wait.",
        "Only after the caller says yes, call the same tool again with confirmed set to true.",
        "In tool calls write dates as YYYY-MM-DD and times as 24-hour HH:MM.",
        "When speaking, say times naturally, like five ten PM.",
        "When the caller says goodbye or has nothing else to ask, call the end_call tool.",
    ]
    if now is not None:
        lines.append(f"Today is {now:%A %Y-%m-%d} and the time is {now:%H:%M}.")
        lines.append(
            "Calendar for the next two weeks. Use it for words like tomorrow or Friday and"
            " never count days yourself. A weekday name means the nearest one in this list:"
            f" {calendar_text(now)}."
        )
    return "\n".join(lines)
