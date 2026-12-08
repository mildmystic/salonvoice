"""SalonVoice browser agent: Deepgram (sunta hai) -> Groq (sochta hai) -> Cartesia (bolta hai)."""

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import EndWorkerFrame, LLMRunFrame, TTSSpeakFrame
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.groq.llm import GroqLLMService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner

from salon.api_client import SalonApi
from salon.config import load_config, system_prompt
from salon.latency import TurnRecorder, summarize
from salon.store import CallStore
from salon.tools import SalonTools, _clean_phone, guarded

HERE = Path(__file__).resolve().parent
DEFAULT_VOICE = "86e30c1d-714b-4074-a1f2-1cb6b552fb49"

# Project root ki .env se keys aur settings padhta hai, phir agent.yaml.
load_dotenv(HERE.parent / ".env", override=True)
CONFIG = load_config(HERE / "agent.yaml")
TIMEZONE = CONFIG.get("timezone", "Asia/Kolkata")
# Kaun sa LLM chalana hai, agent.yaml se (nahi diya toh purana model).
MODEL = CONFIG.get("llm_model") or "openai/gpt-oss-120b"


# Call khatam karta hai: pehle alvida bolta hai, phir pipeline band karta hai.
# result_callback pehle bulana zaroori hai, nahi toh LLM atka rehta hai.
async def end_call(params: FunctionCallParams):
    """End the call politely once the caller says goodbye or needs nothing else."""
    await params.llm.push_frame(TTSSpeakFrame("Thank you for calling. Goodbye!"))
    await params.result_callback(None)
    await params.llm.push_frame(EndWorkerFrame(), FrameDirection.DOWNSTREAM)


# Ek call ka poora kaam: services (STT, LLM, TTS) banana, tools jodna aur pipeline chalana.
async def run_bot(transport: BaseTransport, runner_args: RunnerArguments) -> None:
    store = CallStore()  # transcript aur latency database mein save karne ke liye
    await store.start()
    recorder = TurnRecorder()
    api = SalonApi.from_env()  # salon API se baat karne ke liye
    tools = SalonTools(api, TIMEZONE)
    # Asli phone call mein caller ka number Twilio ke caller ID se milega (Phase 3). Browser test
    # mein hum .env ka TEST_CALLER_PHONE use karte hain, taaki number bolna na pade.
    caller_phone = _clean_phone(os.environ["TEST_CALLER_PHONE"])

    # Har tool ka jawab yahin se jata hai: pehle terminal mein "TOOL ..." line chhapta hai
    # (kaunsa tool, kaun se arguments, kya jawab), phir LLM ko jawab deta hai.
    async def reply(params: FunctionCallParams, work):
        result = await guarded(work)
        name = getattr(params, "function_name", "?")
        logger.info(f"TOOL {name} {getattr(params, 'arguments', '')} -> {result}")
        await params.result_callback(result)

    # Neeche ke chhote functions LLM ke "tools" hain. Docstring hi LLM ko batati hai ki
    # tool kya karta hai. Asli kaam tools.py karta hai.
    async def list_services(params: FunctionCallParams):
        """List the salon's services with duration in minutes and price in Indian rupees."""
        await reply(params, tools.list_services())

    async def check_availability(params: FunctionCallParams, service: str, date: str, stylist: str):
        """Find free start times for a service on one day.

        Args:
            service: Name of the service, for example Haircut.
            date: The day as YYYY-MM-DD.
            stylist: Stylist name, or an empty string for any stylist.
        """
        await reply(params, tools.check_availability(service, date, stylist))

    async def book_appointment(
        params: FunctionCallParams,
        service: str,
        date: str,
        time: str,
        customer_name: str,
        stylist: str,
        confirmed: bool,
    ):
        """Book an appointment in two steps.

        First call with confirmed false to get the read_back details and say them aloud.
        After the caller says yes, call again with the same details and confirmed true.

        Args:
            service: Name of the service, for example Haircut.
            date: The day as YYYY-MM-DD.
            time: Start time as 24-hour HH:MM.
            customer_name: The caller's name.
            stylist: Stylist name, or an empty string for any stylist.
            confirmed: False on the first call. True only on the second call, after a yes.
        """
        work = tools.book(service, date, time, customer_name, caller_phone, stylist, confirmed)
        await reply(params, work)

    async def list_my_appointments(params: FunctionCallParams):
        """List the caller's upcoming appointments, with their ids."""
        await reply(params, tools.list_mine(caller_phone))

    async def reschedule_appointment(
        params: FunctionCallParams,
        appointment_id: int,
        new_date: str,
        new_time: str,
        confirmed: bool,
    ):
        """Move an appointment in two steps.

        First call with confirmed false to get the read_back details and say them aloud.
        After the caller says yes, call again with the same details and confirmed true.

        Args:
            appointment_id: The id from list_my_appointments.
            new_date: The new day as YYYY-MM-DD.
            new_time: The new start time as 24-hour HH:MM.
            confirmed: False on the first call. True only on the second call, after a yes.
        """
        work = tools.reschedule(appointment_id, caller_phone, new_date, new_time, confirmed)
        await reply(params, work)

    async def cancel_appointment(params: FunctionCallParams, appointment_id: int, confirmed: bool):
        """Cancel an appointment in two steps.

        First call with confirmed false to get the read_back details and say them aloud.
        After the caller says yes, call again with the same details and confirmed true.

        Args:
            appointment_id: The id from list_my_appointments.
            confirmed: False on the first call. True only on the second call, after a yes.
        """
        await reply(params, tools.cancel(appointment_id, caller_phone, confirmed))

    # Pipeline ke teen hisse: kaan (Deepgram), dimaag (Groq) aur awaaz (Cartesia).
    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(voice=CONFIG.get("voice_id") or DEFAULT_VOICE),
    )
    now = datetime.now(ZoneInfo(TIMEZONE))  # prompt mein aaj ki date daalne ke liye
    llm_settings = {"model": MODEL, "system_instruction": system_prompt(CONFIG, now)}
    if MODEL.startswith("openai/gpt-oss"):
        llm_settings["reasoning_effort"] = "low"  # ye setting sirf gpt-oss jaise models ke liye hai
    llm = GroqLLMService(
        api_key=os.environ["GROQ_API_KEY"],
        settings=GroqLLMService.Settings(**llm_settings),
    )
    # Saare tools LLM ke context mein jodte hain, taaki LLM inhe bula sake.
    context = LLMContext(
        tools=[
            list_services,
            check_availability,
            book_appointment,
            list_my_appointments,
            reschedule_appointment,
            cancel_appointment,
            end_call,
        ]
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    # Awaaz ka raasta: mic -> sunna -> samajhna -> sochna -> bolna -> speaker.
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    latency_observer = UserBotLatencyObserver()
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[latency_observer],
    )

    # Har jawab ki latency (STT/LLM/TTS ke ms) log aur save karne ke liye.
    @latency_observer.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(observer, breakdown):
        latency = summarize(breakdown)
        recorder.set_latency(latency)
        logger.info(f"LATENCY {latency}")

    # Caller ki baat khatam hone par transcript database mein save hota hai.
    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        if message.content:
            tools.user_spoke(message.content)  # pehle code ko batao ki caller bola, phir save karo
            await store.add_turn(recorder.turn("user", message.content))

    # Bot ka poora jawab (latency ke saath) database mein save hota hai.
    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            await store.add_turn(recorder.turn("assistant", message.content))

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    # Browser ready hote hi bot pehle greeting bolta hai.
    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        context.add_message(
            {"role": "developer", "content": f"Greet the caller with: {CONFIG['greeting']}"}
        )
        await worker.queue_frames([LLMRunFrame()])

    # Caller ke chhodte hi call band ho jati hai.
    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    try:
        await runner.run()
    finally:
        await store.close()  # call ka end time likhta hai
        await api.close()  # API connection band karta hai


# Pipecat har nayi browser call par ise bulata hai.
async def bot(runner_args: RunnerArguments):
    transport_params = {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
