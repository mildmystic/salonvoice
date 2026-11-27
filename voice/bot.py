"""SalonVoice browser agent: Deepgram (hear) -> Groq (think) -> Cartesia (speak)."""

import os
from pathlib import Path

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

from salon.config import load_config, system_prompt
from salon.latency import TurnRecorder, summarize
from salon.store import CallStore

HERE = Path(__file__).resolve().parent
DEFAULT_VOICE = "86e30c1d-714b-4074-a1f2-1cb6b552fb49"

load_dotenv(HERE.parent / ".env", override=True)
CONFIG = load_config(HERE / "agent.yaml")


async def list_services(params: FunctionCallParams):
    """List the salon's services with duration in minutes and price in Indian rupees."""
    await params.result_callback({"services": CONFIG["services"]})


async def end_call(params: FunctionCallParams):
    """End the call politely once the caller says goodbye or needs nothing else."""
    await params.llm.push_frame(TTSSpeakFrame("Thank you for calling. Goodbye!"))
    await params.result_callback(None)
    await params.llm.push_frame(EndWorkerFrame(), FrameDirection.DOWNSTREAM)


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments) -> None:
    store = CallStore()
    await store.start()
    recorder = TurnRecorder()

    stt = DeepgramSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(voice=CONFIG.get("voice_id") or DEFAULT_VOICE),
    )
    llm = GroqLLMService(
        api_key=os.environ["GROQ_API_KEY"],
        settings=GroqLLMService.Settings(
            model="openai/gpt-oss-120b",
            reasoning_effort="low",
            system_instruction=system_prompt(CONFIG),
        ),
    )

    context = LLMContext(tools=[list_services, end_call])
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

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

    @latency_observer.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(observer, breakdown):
        latency = summarize(breakdown)
        recorder.set_latency(latency)
        logger.info(f"LATENCY {latency}")

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        if message.content:
            await store.add_turn(recorder.turn("user", message.content))

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            await store.add_turn(recorder.turn("assistant", message.content))

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        context.add_message(
            {"role": "developer", "content": f"Greet the caller with: {CONFIG['greeting']}"}
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    try:
        await runner.run()
    finally:
        await store.close()


async def bot(runner_args: RunnerArguments):
    transport_params = {
        "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    }
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
