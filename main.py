import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from panel import router

def create_app(*, database: Path | None = None, site_config: Path = Path("data/sitios.json")) -> FastAPI:
    app = FastAPI(title="Web Incident Monitor")
    app.state.database = database or Path(os.getenv("MONITOR_DATABASE", "data/monitor.sqlite3"))
    app.state.site_config = site_config
    lab_port = os.getenv("MONITOR_LAB_PORT")
    app.state.lab_url = os.getenv("MONITOR_LAB_URL") or (f"http://127.0.0.1:{int(lab_port)}/" if lab_port else None)
    app.include_router(router)
    app.mount("/assets", StaticFiles(directory=Path(__file__).parent / "recursos_panel"), name="recursos_panel")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
