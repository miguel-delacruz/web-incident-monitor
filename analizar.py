import argparse
import base64
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from adaptador_openrouter import (
    PROMPT_VERSION, SYSTEM_PROMPT, AdapterResult, AnalysisResult, Evidence, RouterConfig, read_router_config, request_analysis,
)
from referencias import read_capture, read_observation
from persistencia import ProcessLockBusy, database_process_lock, open_database

DAILY_REQUEST_LIMIT = 3
MIN_REQUEST_INTERVAL = timedelta(seconds=60)
SIMULATED_MODEL = "laboratorio-simulado-v1"


def evidence_text(observation: dict) -> dict:
    links = []
    for link in observation["links"][:15]:
        try:
            url = urlsplit(link["url"])
            port = url.port
        except ValueError:
            continue
        if url.scheme in ("http", "https") and url.hostname:
            links.append({"esquema": url.scheme, "host": url.hostname[:180], "puerto": port,
                          "ruta": url.path[:300], "etiqueta": link["label"][:120]})
    return {
        "id": observation["id"], "fecha_utc": observation["observed_at_utc"], "http": observation["status_code"],
        "texto_visible": (observation["visible_text"] or "")[:3500], "enlaces": links,
    }


def image_part(image: Image.Image) -> dict:
    image.thumbnail((1024, 768))
    with BytesIO() as data:
        image.save(data, format="JPEG", quality=82)
        encoded = base64.b64encode(data.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def simulate(before: dict, after: dict, *, blank_image: bool, same_image: bool) -> AdapterResult:
    # Casos del laboratorio para ejercitar el flujo local. No se ejecuta un modelo.
    text = after["texto_visible"]
    if not text and blank_image:
        classification, priority = "alteracion_sospechosa", "alta"
        observed = "La captura se ve uniforme y no se extrajo texto visible."
    elif "Lucky Harbor" in text and "Estudio Jurídico Aurora" not in text:
        classification, priority = "alteracion_sospechosa", "alta"
        observed = "Lucky Harbor aparece donde estaba la identidad del Estudio Jurídico Aurora."
    elif same_image and before["texto_visible"] == text and before["enlaces"] == after["enlaces"]:
        classification, priority = "sin_indicios_relevantes", "baja"
        observed = "El texto extraído y los destinos de enlaces coinciden con la referencia."
    elif "Nueva asesoría de marcas" in text and "Estudio Jurídico Aurora" in text:
        classification, priority = "cambio_aparentemente_coherente", "media"
        observed = "El estudio conserva su identidad y anuncia una asesoría de marcas."
    else:
        classification, priority = "evidencia_insuficiente", "media"
        observed = "La simulación no reconoce este cambio; revisa las señales de comparación."

    return AdapterResult(result=AnalysisResult(
        clasificacion=classification,
        resumen=observed,
        diferencias=[] if classification == "sin_indicios_relevantes" else [observed],
        evidencias=[Evidence(origen="comparacion", detalle=observed)],
        prioridad=priority,
        recomendaciones=["Revisar la evidencia con el encargado antes de cambiar la referencia."],
        limitaciones=["Salida simulada con reglas del laboratorio; no es una evaluación del modelo."],
    ))


def analysis_report(row: sqlite3.Row, *, cached: bool) -> dict:
    return {
        "state": row["state"], "source": row["source"], "model": row["model"],
        "prompt_version": row["prompt_version"], "reference_version": row["reference_version"],
        "observation_id": row["observation_id"], "cached": cached,
        "analysis": json.loads(row["result"]) if row["result"] else None, "error": row["error"],
        "usage": json.loads(row["usage"]) if row["usage"] else None,
    }


def analyze_observation(
    database: Path, observation_id: str, *, config: RouterConfig | None = None, refresh: bool = False
) -> dict:
    source = "simulado" if config is None else "openrouter"
    model = SIMULATED_MODEL if config is None else config.model
    unavailable = {"state": "Análisis no disponible", "source": source, "model": model, "observation_id": observation_id}

    with database_process_lock(database, "analysis"), open_database(database) as db:
        observation = read_observation(db, observation_id)
        reference = db.execute("""
            SELECT * FROM reference_versions WHERE site_id = ? ORDER BY version DESC LIMIT 1
        """, (observation["site_id"],)).fetchone()
        if reference is None:
            return {**unavailable, "state": "Sin referencia", "error": "missing_reference"}

        baseline = read_observation(db, reference["observation_id"])
        for item in (baseline, observation):
            if item["status_code"] is None or not 200 <= item["status_code"] < 300:
                return {**unavailable, "error": "insufficient_evidence"}
            if item["visible_text"] is None or any(item[field] for field in (
                "navigation_error", "extraction_error", "capture_error",
            )):
                return {**unavailable, "error": "insufficient_evidence"}
        if observation["requested_url"] != baseline["requested_url"]:
            return {**unavailable, "error": "reference_for_different_url"}

        before_image = read_capture(database.parent, baseline)
        after_image = read_capture(database.parent, observation)
        if before_image is None or after_image is None:
            return {**unavailable, "error": "insufficient_evidence"}
        before = evidence_text(baseline)
        after = evidence_text(observation)
        profile = json.loads(reference["profile"])
        context = {
            "referencia_version": reference["version"],
            "perfil": {"nombre": profile["name"][:160], "actividad": profile["activity"][:300],
                       "idioma_esperado": profile["expected_language"][:30],
                       "identidad": [element[:160] for element in profile["identity_elements"][:6]]},
            "antes": before,
            "despues": after,
        }
        blank_image = all(low == high for low, high in after_image.getextrema())
        before_part, after_part = image_part(before_image), image_part(after_image)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": json.dumps(context, ensure_ascii=False, sort_keys=True)},
                {"type": "text", "text": "Captura antes, referencia aprobada"}, before_part,
                {"type": "text", "text": "Captura después, observación actual"}, after_part,
            ]},
        ]
        identity = [source, model, config.provider if config else None, PROMPT_VERSION, messages,
                    blank_image if config is None else None]
        fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        if not refresh:
            cached = db.execute("""
                SELECT * FROM content_analyses WHERE fingerprint = ? AND result IS NOT NULL ORDER BY id DESC LIMIT 1
            """, (fingerprint,)).fetchone()
            if cached is not None:
                return analysis_report(cached, cached=True)

        now = datetime.now(UTC)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if config is not None:
                day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
                attempts = db.execute("""
                    SELECT count(*) FROM content_analyses
                    WHERE source = 'openrouter' AND started_at_utc >= ?
                """, (day_start.isoformat(),)).fetchone()
                if attempts[0] >= DAILY_REQUEST_LIMIT:
                    return {**unavailable, "error": "local_daily_limit"}
                recent = db.execute("SELECT max(started_at_utc) FROM content_analyses WHERE source = 'openrouter'").fetchone()[0]
                if recent and now - datetime.fromisoformat(recent) < MIN_REQUEST_INTERVAL:
                    return {**unavailable, "error": "local_rate_limit"}

            attempt = db.execute("""
                INSERT INTO content_analyses (observation_id, site_id, reference_version, fingerprint,
                    source, model, prompt_version, started_at_utc, state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'En curso')
            """, (observation_id, observation["site_id"], reference["version"], fingerprint,
                  source, model, PROMPT_VERSION, now.isoformat())).lastrowid

        if config is None:
            outcome = simulate(before, after, blank_image=blank_image, same_image=before_part == after_part)
        else:
            outcome = request_analysis(config, messages)
        state = "Analizado" if outcome.result is not None else "Análisis no disponible"
        with db:
            db.execute("""
                UPDATE content_analyses SET state = ?, result = ?, error = ?, usage = ? WHERE id = ?
            """, (state, outcome.result.model_dump_json() if outcome.result else None,
                  outcome.error, json.dumps(outcome.usage) if outcome.usage is not None else None, attempt))
        row = db.execute("SELECT * FROM content_analyses WHERE id = ?", (attempt,)).fetchone()
        return analysis_report(row, cached=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analiza una observación con su referencia aprobada.")
    parser.add_argument("observation_id")
    parser.add_argument("--db", type=Path, default=Path("data/monitor.sqlite3"))
    parser.add_argument("--refresh", action="store_true", help="Regenera un resultado guardado.")
    parser.add_argument("--live", action="store_true", help="Solicita una consulta manual a OpenRouter.")
    args = parser.parse_args(argv)

    config = None
    if args.live:
        config = read_router_config()
        if config is None:
            print(json.dumps({"state": "Análisis no disponible", "source": "openrouter", "error": "live_not_configured"}))
            return 1

    try:
        report = analyze_observation(args.db, args.observation_id, config=config, refresh=args.refresh)
    except ProcessLockBusy:
        print(json.dumps({"state": "Análisis no disponible", "error": "analysis_already_running"}))
        return 1
    except ValueError as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error):
        parser.exit(2, "No se pudo leer o guardar el análisis. Revisa la base y los permisos.\n")

    print(json.dumps(report, indent=2))
    return int(report["state"] != "Analizado")


if __name__ == "__main__":
    raise SystemExit(main())
