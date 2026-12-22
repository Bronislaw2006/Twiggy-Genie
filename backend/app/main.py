from fastapi import FastAPI

from app.api.eval import router as eval_router

app = FastAPI(
    title="Twiggy Genie",
    description="AI-powered food ordering platform.",
    version="0.1.0",
)

app.include_router(eval_router)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy", "service": "twiggy-genie"}
