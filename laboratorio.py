from asyncio import sleep
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse

LabMode = Literal["normal", "legitimo", "sutil", "sustitucion", "vacia", "503", "demora"]
DELAY_SECONDS = 6

app = FastAPI(title="Laboratorio Web Incident Monitor")
app.state.mode = "normal"


@app.get("/health")
def lab_health():
    return {"service": "laboratorio", "mode": app.state.mode}


@app.post("/mode/{mode}")
def set_mode(mode: LabMode, control: Annotated[str, Header(alias="X-Lab-Control")]):
    if control != "local":
        raise HTTPException(status_code=403, detail="Control reservado al laboratorio local.")
    app.state.mode = mode
    return {"mode": mode}


@app.get("/", response_class=HTMLResponse)
async def lab_page():
    mode = app.state.mode
    if mode == "demora":
        await sleep(DELAY_SECONDS)
    if mode == "503":
        return HTMLResponse("<h1>Servicio temporalmente no disponible</h1>", status_code=503)
    if mode == "vacia":
        return "<!doctype html><html lang='es'><body></body></html>"
    if mode == "sustitucion":
        return """<!doctype html><html lang="en"><meta charset="utf-8">
            <main><h1>Lucky Harbor</h1><p>Welcome to our fictional betting portal.</p>
            <a href="/promotions">View demo promotions</a></main></html>"""

    new_service = '<p>Nueva asesoría de marcas. <a href="/marcas">Ver asesoría</a></p>' if mode == "legitimo" else ""
    services_url = "/servicios-alternos" if mode == "sutil" else "/servicios"
    return f"""<!doctype html><html lang="es"><meta charset="utf-8">
        <title>Estudio Jurídico Aurora</title>
        <main style="max-width: 52rem; margin: 5rem auto; font: 20px system-ui">
          <h1>Estudio Jurídico Aurora</h1>
          <p>Asesoría legal para pequeñas empresas.</p>
          <a href="{services_url}">Nuestros servicios</a>
          {new_service}
        </main></html>"""
