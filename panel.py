import json
import os
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx2
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from adaptador_openrouter import read_router_config
from incidentes import list_incidents
from laboratorio import LabMode
from sitios import Site, can_observe, load_sites
from persistencia import ProcessLockBusy, open_database, recent_checks

ROOT = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=ROOT / "plantillas_panel")
STALE_AFTER = timedelta(minutes=2)
CLASSIFICATIONS = {
    "sin_indicios_relevantes": "Sin indicios relevantes",
    "cambio_aparentemente_coherente": "Cambio aparentemente coherente",
    "alteracion_sospechosa": "Alteración sospechosa",
    "evidencia_insuficiente": "Evidencia insuficiente",
}


def format_utc(timestamp: str) -> str:
    try:
        return datetime.fromisoformat(timestamp).astimezone(UTC).strftime("%d/%m/%Y · %H:%M UTC")
    except ValueError:
        return timestamp


TEMPLATES.env.filters["utc"] = format_utc


def require_local(request: Request) -> None:
    local_names = {"127.0.0.1", "::1", "localhost"}
    compose_local_port = os.getenv("MONITOR_COMPOSE") == "1"
    if (request.client is None or request.url.hostname not in local_names
            or (request.client.host not in local_names and not compose_local_port)):
        raise HTTPException(403, "El panel solo admite conexiones locales.")


def require_same_origin(request: Request) -> None:
    if request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Abre el panel local para realizar esta acción.")


router = APIRouter(dependencies=[Depends(require_local)], include_in_schema=False)


def catalog(request: Request, db: sqlite3.Connection) -> dict[str, dict]:
    config_path = request.app.state.site_config
    sites = {
        row["id"]: {**dict(row), "identity_elements": json.loads(row["identity_elements"])}
        for row in db.execute("SELECT * FROM sites")
    }
    if config_path.is_file():
        sites.update({key: asdict(site) for key, site in load_sites(config_path).items()})
    for key, site in load_sites(ROOT / "sitios.laboratorio.example.json").items():
        sites.setdefault(key, asdict(site))
        if request.app.state.lab_url is not None:
            sites[key]["url"] = request.app.state.lab_url
    return sites


def observation_query(db: sqlite3.Connection, observation_id: str) -> sqlite3.Row:
    observation = db.execute("SELECT * FROM observations WHERE id = ?", (observation_id,)).fetchone()
    if observation is None:
        raise HTTPException(404, "No se encontró la observación.")
    return observation


def current_reference(db: sqlite3.Connection, site_id: str) -> sqlite3.Row | None:
    return db.execute("""
        SELECT * FROM reference_versions WHERE site_id = ? ORDER BY version DESC LIMIT 1
    """, (site_id,)).fetchone()


def latest_analysis(db: sqlite3.Connection, observation_id: str, version: int) -> dict | None:
    row = db.execute("""
        SELECT * FROM content_analyses
        WHERE observation_id = ? AND reference_version = ?
        ORDER BY id DESC LIMIT 1
    """, (observation_id, version)).fetchone()
    if row is None:
        return None
    return {**dict(row), "result": json.loads(row["result"]) if row["result"] else None,
            "usage": json.loads(row["usage"]) if row["usage"] else None}


def content_status(observation: sqlite3.Row | None, reference: sqlite3.Row | None, analysis: dict | None) -> str:
    if observation is None:
        return "Sin observaciones"
    if observation["navigation_error"] or observation["capture_error"] or not observation["screenshot_file"]:
        return "Fallo de captura"
    if observation["extraction_error"]:
        return "Fallo de extracción"
    if reference is None:
        return "Sin referencia"
    if analysis and analysis["result"]:
        classification = CLASSIFICATIONS.get(analysis["result"]["clasificacion"], "Análisis disponible")
        return f"{classification} · simulado" if analysis["source"] == "simulado" else classification
    if analysis and analysis["state"] == "Análisis no disponible":
        return analysis["state"]
    return "Pendiente de análisis"


def site_summary(db: sqlite3.Connection, site: dict) -> dict:
    site_id = site["id"]
    checks = recent_checks(db, site_id, limit=1)
    last = checks[0] if checks else None
    opened = db.execute("""
        SELECT 1 FROM incidents WHERE site_id = ? AND recovery_check_id IS NULL
    """, (site_id,)).fetchone() is not None
    observation = db.execute("""
        SELECT * FROM observations WHERE site_id = ? ORDER BY observed_at_utc DESC, rowid DESC LIMIT 1
    """, (site_id,)).fetchone()
    reference = current_reference(db, site_id)
    analysis = latest_analysis(db, observation["id"], reference["version"]) if observation and reference else None
    if opened:
        http = "Incidente abierto"
    elif last is None:
        http = "Sin datos"
    else:
        http = "Disponible" if last["error"] is None else "Fallo sin confirmar"
    stale = bool(last and datetime.now(UTC) - datetime.fromisoformat(last["checked_at_utc"]) > STALE_AFTER)
    return {**site, "http": http, "last": last, "stale": stale, "open_incident": opened,
            "observation": observation, "content": content_status(observation, reference, analysis)}


@router.get("/", response_class=HTMLResponse)
def dashboard_home(request: Request):
    with open_database(request.app.state.database) as db:
        sites = [site_summary(db, site) for site in catalog(request, db).values()]
        observed = max((site for site in sites if site["observation"]),
                       key=lambda site: site["observation"]["observed_at_utc"], default=None)
        measured = max((site for site in sites if site["last"]),
                       key=lambda site: site["last"]["checked_at_utc"], default=None)
        activity = list(reversed(recent_checks(db, measured["id"], limit=8))) if measured else []
    peak = max((check["duration_ms"] for check in activity), default=0) or 1
    for check in activity:
        check["relative_height"] = round(max(0, min(100, check["duration_ms"] * 100 / peak)), 2)
        check["hour_utc"] = check["checked_at_utc"][11:16]
    return TEMPLATES.TemplateResponse(request, "resumen.html", {
        "sites": sites, "open_count": sum(site["open_incident"] for site in sites), "refresh": True,
        "featured": observed, "measured": measured, "activity": activity,
    })


@router.get("/sites/{site_id}", response_class=HTMLResponse)
def dashboard_site(request: Request, site_id: str):
    with open_database(request.app.state.database) as db:
        site = catalog(request, db).get(site_id)
        if site is None:
            raise HTTPException(404, "No se encontró el sitio.")
        summary = site_summary(db, site)
        checks = recent_checks(db, site_id, limit=10)
        incidents = list_incidents(db, site_id)[:10]
        observations = db.execute("""
            SELECT * FROM observations WHERE site_id = ? ORDER BY observed_at_utc DESC, rowid DESC LIMIT 10
        """, (site_id,)).fetchall()
        reference = current_reference(db, site_id)
    return TEMPLATES.TemplateResponse(request, "sitio.html", {
        "site": summary, "checks": checks, "incidents": incidents, "observations": observations,
        "reference": reference, "can_capture": can_observe(site["url"]),
        "can_change_lab_mode": site_id == "laboratorio" and request.app.state.lab_url is not None,
    })


@router.get("/observations/{observation_id}", response_class=HTMLResponse)
def dashboard_observation(request: Request, observation_id: str):
    with open_database(request.app.state.database) as db:
        observation = observation_query(db, observation_id)
        site = db.execute("SELECT * FROM sites WHERE id = ?", (observation["site_id"],)).fetchone()
        reference = current_reference(db, site["id"])
        before = observation_query(db, reference["observation_id"]) if reference else None
        analysis = latest_analysis(db, observation_id, reference["version"]) if reference else None
        previous = None
        if analysis is None and reference:
            previous = db.execute("""
                SELECT reference_version, started_at_utc FROM content_analyses
                WHERE observation_id = ? AND result IS NOT NULL ORDER BY id DESC LIMIT 1
            """, (observation_id,)).fetchone()
        reviews = db.execute("""
            SELECT * FROM content_reviews WHERE observation_id = ? ORDER BY id DESC LIMIT 10
        """, (observation_id,)).fetchall()
    return TEMPLATES.TemplateResponse(request, "observacion.html", {
        "site": site, "observation": observation, "reference": reference, "before": before, "analysis": analysis,
        "status": content_status(observation, reference, analysis), "reviews": reviews, "previous": previous,
        "openrouter_enabled": bool(reference and site["id"] == "laboratorio" and read_router_config()),
        "before_links": json.loads(before["links"]) if before else [],
        "after_links": json.loads(observation["links"]),
    })


@router.get("/observations/{observation_id}/capture")
def dashboard_capture(request: Request, observation_id: str):
    database = request.app.state.database
    with open_database(database) as db:
        observation = observation_query(db, observation_id)
    capture_dir = database.parent.resolve() / "captures"
    path = capture_dir / f"{observation['id']}.png"
    if (observation["screenshot_file"] != f"captures/{path.name}"
            or path.resolve().parent != capture_dir or not path.is_file()):
        raise HTTPException(404, "La captura no está disponible.")
    return FileResponse(path, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


class Reviewer(BaseModel):
    reviewer: str = Field(min_length=1, max_length=120)


class Review(Reviewer):
    decision: Literal["Pendiente de revisión", "Revisión realizada", "Cambio legítimo"]


class AnalysisRequest(BaseModel):
    source: Literal["simulado", "openrouter"] = "simulado"


class LabModeRequest(BaseModel):
    mode: LabMode


@router.post("/laboratorio/modo", dependencies=[Depends(require_same_origin)])
def set_lab_mode_from_dashboard(request: Request, payload: LabModeRequest):
    lab_url = request.app.state.lab_url
    if not lab_url or not can_observe(lab_url):
        raise HTTPException(503, "Arranca el panel y el laboratorio con iniciar.cmd.")
    try:
        with httpx2.Client(timeout=3, trust_env=False) as client:
            base = lab_url.rstrip("/")
            health = client.get(f"{base}/health")
            health.raise_for_status()
            if health.json().get("service") != "laboratorio":
                raise HTTPException(503, "El puerto configurado no corresponde al laboratorio.")
            response = client.post(f"{base}/mode/{payload.mode}", headers={"X-Lab-Control": "local"})
            response.raise_for_status()
    except (httpx2.HTTPError, ValueError, AttributeError) as error:
        raise HTTPException(503, "No se pudo cambiar el modo del laboratorio local.") from error
    return {"message": f"Modo del laboratorio: {payload.mode}. Ahora puedes tomar la captura."}


@router.post("/observations/{observation_id}/review", dependencies=[Depends(require_same_origin)])
def record_content_review(request: Request, observation_id: str, payload: Review):
    reviewer = payload.reviewer.strip()
    if not reviewer:
        raise HTTPException(422, "Indica el nombre de quien revisó.")
    with open_database(request.app.state.database) as db, db:
        observation_query(db, observation_id)
        db.execute("""
            INSERT INTO content_reviews (observation_id, decision, reviewer, reviewed_at_utc) VALUES (?, ?, ?, ?)
        """, (observation_id, payload.decision, reviewer, datetime.now(UTC).isoformat(timespec="seconds")))
    return {"message": "Revisión guardada."}


@router.post("/observations/{observation_id}/approve", dependencies=[Depends(require_same_origin)])
def approve_from_dashboard(request: Request, observation_id: str, payload: Reviewer):
    try:
        from referencias import approve_reference
    except ModuleNotFoundError as error:
        raise HTTPException(503, "Instala las dependencias de navegador para aprobar capturas.") from error
    database = request.app.state.database
    try:
        with open_database(database) as db:
            observation_query(db, observation_id)
            reference = approve_reference(db, database.parent, observation_id, payload.reviewer)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"message": f"Referencia v{reference['version']} aprobada."}


@router.post("/observations/{observation_id}/analyze", dependencies=[Depends(require_same_origin)])
def analyze_from_dashboard(request: Request, observation_id: str, payload: AnalysisRequest | None = None):
    try:
        from analizar import analyze_observation
    except ModuleNotFoundError as error:
        raise HTTPException(503, "Instala las dependencias de navegador para analizar capturas.") from error
    database = request.app.state.database
    config = None
    if payload is not None and payload.source == "openrouter":
        with open_database(database) as db:
            observation = observation_query(db, observation_id)
        if observation["site_id"] != "laboratorio":
            raise HTTPException(422, "En el panel, OpenRouter está habilitado para las capturas del laboratorio.")
        config = read_router_config()
        if config is None:
            raise HTTPException(503, "OpenRouter no está habilitado o falta la configuración local.")

    try:
        result = analyze_observation(database, observation_id, config=config)
    except ProcessLockBusy as error:
        raise HTTPException(409, "Ya hay un análisis en curso.") from error
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    if result["state"] != "Analizado":
        raise HTTPException(409, f"{result['state']}. Revisa la evidencia y la referencia aprobada.")
    return {"message": "Análisis de OpenRouter disponible." if config else "Análisis simulado disponible."}


@router.post("/sites/{site_id}/capture", dependencies=[Depends(require_same_origin)])
def capture_from_dashboard(request: Request, site_id: str):
    try:
        from observar import observe_site
    except ModuleNotFoundError as error:
        raise HTTPException(503, "Instala las dependencias de navegador para tomar capturas.") from error
    database = request.app.state.database
    with open_database(database) as db:
        values = catalog(request, db).get(site_id)
    if values is None:
        raise HTTPException(404, "No se encontró el sitio.")
    try:
        observation = observe_site(database, Site(**values))
    except ProcessLockBusy as error:
        raise HTTPException(409, "Ya hay una captura en curso.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"location": str(request.url_for("dashboard_observation", observation_id=observation.id))}
