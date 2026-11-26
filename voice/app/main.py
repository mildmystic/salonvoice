from fastapi import FastAPI

app = FastAPI(title="SalonVoice Voice Worker")


@app.get("/health")
def health() -> dict[str, str]:
    # Phase 1 adds the Pipecat pipeline to this service.
    return {"status": "ok", "service": "voice"}
