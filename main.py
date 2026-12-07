from fastapi import FastAPI

app = FastAPI(title="Web Incident Monitor")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
