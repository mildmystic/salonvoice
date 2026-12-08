from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from salon.config import load_config, system_prompt
from salon.latency import TurnRecorder, summarize

VALID = """
salon_name: Test Salon
greeting: Hello
prompt: You are a receptionist.
services:
  - {name: Haircut, duration_minutes: 30, price_inr: 300}
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "agent.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_config_loads(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID))

    assert config["services"][0]["price_inr"] == 300
    assert "end_call" in system_prompt(config)


def test_service_without_price_is_rejected(tmp_path: Path) -> None:
    broken = VALID.replace(", price_inr: 300", "")

    with pytest.raises(ValueError, match="price_inr"):
        load_config(write(tmp_path, broken))


def test_real_agent_yaml_is_valid() -> None:
    path = Path(__file__).parent.parent / "agent.yaml"
    if not path.exists():
        pytest.skip("agent.yaml not present")

    load_config(path)


def test_summarize_reads_each_stage() -> None:
    breakdown = SimpleNamespace(
        total_secs=1.5,
        ttfb=[
            SimpleNamespace(processor="DeepgramSTTService#0", duration_secs=0.5),
            SimpleNamespace(processor="GroqLLMService#0", duration_secs=0.3),
            SimpleNamespace(processor="GroqLLMService#0", duration_secs=0.9),
            SimpleNamespace(processor="CartesiaTTSService#0", duration_secs=0.06),
        ],
    )
    assert summarize(breakdown) == {"stt_ms": 500, "llm_ms": 300, "tts_ms": 60, "total_ms": 1500}


def test_latency_goes_to_next_reply_only() -> None:
    recorder = TurnRecorder()
    recorder.set_latency({"total_ms": 900})

    assert "total_ms" not in recorder.turn("user", "hi")
    assert recorder.turn("assistant", "hello")["total_ms"] == 900
    assert "total_ms" not in recorder.turn("assistant", "again")


# Prompt mein aaj ki date aur "confirmed" wala rule hona chahiye.
def test_prompt_has_today_and_the_confirmation_rule(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID))
    now = datetime(2030, 12, 10, 17, 10, tzinfo=ZoneInfo("Asia/Kolkata"))

    prompt = system_prompt(config, now)

    assert "2030-12-10" in prompt
    assert "confirmed" in prompt
