from fastapi import FastAPI

app = FastAPI(
    title="Twiggy Genie",
    description="AI-powered food ordering platform.",
    version="0.1.0",
)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy", "service": "twiggy-genie"}
