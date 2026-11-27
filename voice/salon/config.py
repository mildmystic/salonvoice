"""Reads and checks agent.yaml."""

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


def system_prompt(config: dict[str, Any]) -> str:
    return (
        f"{config['prompt'].strip()}\n"
        "Reply in one or two short spoken sentences.\n"
        "When the caller says goodbye or has nothing else to ask, call the end_call tool."
    )
