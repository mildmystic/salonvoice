from fastapi import FastAPI

from app.routers.salon import router as salon_router

app = FastAPI(title="SalonVoice API")

# Salon wale saare endpoints (services, availability, booking...) yahan jod diye.
app.include_router(salon_router)


# Chhota sa health check: Docker aur CI isse dekhte hain ki API zinda hai ya nahi.
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "api"}
