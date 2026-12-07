import argparse
import json
import sqlite3
import unicodedata
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from persistencia import open_database

PREVIEW_SIZE = (136, 77)
MAX_CAPTURE_PIXELS = 2_000_000


def read_observation(db: sqlite3.Connection, observation_id: str) -> dict:
    row = db.execute("SELECT * FROM observations WHERE id = ?", (observation_id,)).fetchone()
    if row is None:
        raise ValueError("No se encontró esa observación en la base seleccionada.")
    return {**dict(row), "links": json.loads(row["links"])}


def read_versions(db: sqlite3.Connection, site_id: str) -> list[dict]:
    rows = db.execute("""
        SELECT * FROM reference_versions WHERE site_id = ? ORDER BY version DESC
    """, (site_id,))
    return [{**dict(row), "profile": json.loads(row["profile"])} for row in rows]


def read_capture(data_dir: Path, observation: dict) -> Image.Image | None:
    filename = Path("captures") / f"{observation['id']}.png"
    if observation["screenshot_file"] != filename.as_posix():
        return None
    capture_dir = data_dir.resolve() / "captures"
    path = capture_dir / filename.name
    try:
        if path.resolve().parent != capture_dir:
            return None
        with Image.open(path, formats=["PNG"]) as image:
            if image.width * image.height <= MAX_CAPTURE_PIXELS:
                return image.convert("RGB")
    except (OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None
    return None


def approve_reference(
    db: sqlite3.Connection, data_dir: Path, observation_id: str, reviewer: str
) -> dict:
    reviewer = reviewer.strip()
    if not reviewer:
        raise ValueError("Indica el nombre de quien revisó la observación.")
    observation = read_observation(db, observation_id)
    status = observation["status_code"]
    if status is None or not 200 <= status < 300:
        raise ValueError("La observación requiere un estado HTTP 2xx para aprobarse.")
    if any(observation[field] for field in ("navigation_error", "extraction_error", "capture_error")):
        raise ValueError("La observación tiene errores de navegador o extracción.")
    if not (observation["visible_text"] or "").strip() or read_capture(data_dir, observation) is None:
        raise ValueError("La observación requiere texto visible y una captura disponible para aprobarse.")

    with db:
        db.execute("BEGIN IMMEDIATE")
        site_id = observation["site_id"]
        profile = dict(db.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone())
        if profile["url"] != observation["requested_url"]:
            raise ValueError("La observación corresponde a una URL anterior del perfil.")
        profile["identity_elements"] = json.loads(profile["identity_elements"])

        current = db.execute("""
            SELECT * FROM reference_versions WHERE site_id = ? ORDER BY version DESC LIMIT 1
        """, (site_id,)).fetchone()
        if current is not None and current["observation_id"] == observation_id:
            return {**dict(current), "profile": json.loads(current["profile"])}

        reference = {
            "site_id": site_id,
            "version": 1 if current is None else current["version"] + 1,
            "observation_id": observation_id,
            "approved_at_utc": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "reviewer": reviewer,
        }
        db.execute("""
            INSERT INTO reference_versions (site_id, version, observation_id, approved_at_utc, reviewer, profile)
            VALUES (:site_id, :version, :observation_id, :approved_at_utc, :reviewer, :profile)
        """, {**reference, "profile": json.dumps(profile, ensure_ascii=False)})
    return {**reference, "profile": profile}


def compare_evidence(db: sqlite3.Connection, data_dir: Path, observation_id: str) -> dict:
    observation = read_observation(db, observation_id)
    current = db.execute("""
        SELECT version, observation_id FROM reference_versions WHERE site_id = ? ORDER BY version DESC LIMIT 1
    """, (observation["site_id"],)).fetchone()
    report = {
        "site_id": observation["site_id"],
        "observation_id": observation_id,
        "status_code": observation["status_code"],
        "reference": dict(current) if current is not None else None,
    }

    actual_image = read_capture(data_dir, observation)
    capture_error = observation["navigation_error"] or observation["capture_error"]
    if capture_error or actual_image is None:
        return {**report, "state": "Fallo de captura", "reason": capture_error or "capture_unavailable"}
    if observation["extraction_error"] or observation["visible_text"] is None:
        return {**report, "state": "Fallo de extracción"}
    if current is None:
        return {**report, "state": "Sin referencia"}

    baseline = read_observation(db, current["observation_id"])
    baseline_image = read_capture(data_dir, baseline)
    if baseline_image is None:
        return {**report, "state": "Fallo de captura", "reason": "reference_capture_unavailable"}

    before = unicodedata.normalize("NFC", baseline["visible_text"]).split()
    after = unicodedata.normalize("NFC", observation["visible_text"]).split()
    changes = SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    text_changes = [
        {"before": " ".join(before[i:j]), "after": " ".join(after[k:m])}
        for operation, i, j, k, m in changes if operation != "equal"
    ]
    previous_links = {(link["url"], link["label"]) for link in baseline["links"]}
    actual_links = {(link["url"], link["label"]) for link in observation["links"]}

    visual_difference = None
    if baseline_image.size == actual_image.size:
        delta = ImageChops.difference(baseline_image.resize(PREVIEW_SIZE), actual_image.resize(PREVIEW_SIZE))
        visual_difference = round(sum(ImageStat.Stat(delta).mean) / (3 * 255) * 100, 2)

    return {
        **report,
        "state": "Pendiente de análisis",
        "text_changes": text_changes,
        "links_added": [{"url": url, "label": label} for url, label in sorted(actual_links - previous_links)],
        "links_removed": [{"url": url, "label": label} for url, label in sorted(previous_links - actual_links)],
        "mean_visual_difference_pct": visual_difference,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Revisa y versiona referencias aprobadas por sitio.")
    parser.add_argument("--db", type=Path, default=Path("data/monitor.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("review", help="Lee una observación guardada.").add_argument("observation_id")
    approve = commands.add_parser("approve", help="Registra una aprobación explícita.")
    approve.add_argument("observation_id")
    approve.add_argument("--reviewer", required=True, help="Nombre indicado por quien revisó la observación.")
    commands.add_parser("compare", help="Compara contra la última referencia aprobada.").add_argument("observation_id")
    commands.add_parser("history", help="Consulta las versiones aprobadas.").add_argument("site_id")
    args = parser.parse_args()

    try:
        with open_database(args.db) as db:
            if args.command == "review":
                result = read_observation(db, args.observation_id)
            elif args.command == "approve":
                result = approve_reference(db, args.db.parent, args.observation_id, args.reviewer)
            elif args.command == "compare":
                result = compare_evidence(db, args.db.parent, args.observation_id)
            else:
                result = read_versions(db, args.site_id)
    except ValueError as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error):
        parser.exit(2, "No se pudo abrir o actualizar la base SQLite. Revisa la ruta y los permisos.\n")

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
