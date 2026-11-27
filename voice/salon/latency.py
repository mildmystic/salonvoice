"""Turns Pipecat's timing report into numbers and attaches them to bot replies."""

from typing import Any


def summarize(breakdown: Any) -> dict[str, int | None]:
    """Milliseconds for each stage of one reply. None means not measured."""
    result: dict[str, int | None] = {
        "stt_ms": None,
        "llm_ms": None,
        "tts_ms": None,
        "total_ms": round(breakdown.total_secs * 1000) if breakdown.total_secs else None,
    }
    for item in breakdown.ttfb:
        for stage in ("stt", "llm", "tts"):
            key = f"{stage}_ms"
            if f"{stage.upper()}Service" in item.processor and result[key] is None:
                result[key] = round(item.duration_secs * 1000)
    return result


class TurnRecorder:
    """Holds the latest timing until the reply it belongs to has been spoken."""

    def __init__(self) -> None:
        self._pending: dict[str, int | None] = {}

    def set_latency(self, latency: dict[str, int | None]) -> None:
        self._pending = latency

    def turn(self, role: str, text: str) -> dict[str, Any]:
        row: dict[str, Any] = {"role": role, "text": text}
        if role == "assistant":
            row.update(self._pending)
            self._pending = {}
        return row
