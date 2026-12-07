import json
from dataclasses import replace

import pytest

Image = pytest.importorskip("PIL.Image")

from referencias import approve_reference, compare_evidence, read_versions
from sitios import Site
from persistencia import open_database, save_site


SITE = Site("lab", "Aurora", "http://127.0.0.1:8001/", "Asesoría legal", "es", ("Aurora",))


def add_observation(db, folder, name, *, text="Estudio Aurora", url="/servicios", color="white", status=200,
                    screenshot=True, extraction_error=None):
    filename = f"captures/{name}.png" if screenshot else None
    if filename:
        (folder / "captures").mkdir(exist_ok=True)
        with Image.new("RGB", (136, 77), color) as image:
            image.save(folder / filename)

    with db:
        save_site(db, SITE)
        db.execute("""
            INSERT INTO observations (id, site_id, observed_at_utc, requested_url, final_url, status_code,
                                      visible_text, links, screenshot_file, extraction_error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            name, SITE.id, "2026-12-07T10:00:00.000+00:00", SITE.url, SITE.url, status, text,
            json.dumps([{"url": url, "label": "Servicios"}]), filename, extraction_error,
        ))
    return name


def test_approval_versions_keep_the_previous_observation_and_profile(tmp_path):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        first = add_observation(db, tmp_path, "normal")
        assert compare_evidence(db, tmp_path, first)["state"] == "Sin referencia"
        first_approval = approve_reference(db, tmp_path, first, "Encargada de prueba")
        newer = add_observation(db, tmp_path, "legitimo", text="Estudio Aurora y marcas")
        result = compare_evidence(db, tmp_path, newer)
        assert result["state"] == "Pendiente de análisis"
        assert result["reference"]["observation_id"] == first
        assert result["text_changes"] == [{"before": "", "after": "y marcas"}]
        assert read_versions(db, SITE.id) == [first_approval]
        assert approve_reference(db, tmp_path, first, "Otro nombre") == first_approval

        with db:
            save_site(db, replace(SITE, activity="Registro de marcas"))
        approve_reference(db, tmp_path, newer, "Encargada de prueba")

    with open_database(database) as db:
        latest, old = read_versions(db, SITE.id)
    assert (latest["version"], old["version"]) == (2, 1)
    assert latest["profile"]["activity"] == "Registro de marcas"
    assert old == first_approval


def test_diff_detects_destination_change_with_identical_text_and_visuals(tmp_path):
    with open_database(tmp_path / "monitor.sqlite3") as db:
        first = add_observation(db, tmp_path, "normal")
        approve_reference(db, tmp_path, first, "Encargada de prueba")
        subtle = add_observation(db, tmp_path, "sutil", text="Estudio   Aurora", url="/otro-destino")
        changed = add_observation(db, tmp_path, "sustitucion", text="Lucky Harbor", color="black")
        subtle_result = compare_evidence(db, tmp_path, subtle)
        changed_result = compare_evidence(db, tmp_path, changed)

    assert subtle_result["text_changes"] == []
    assert subtle_result["mean_visual_difference_pct"] == 0
    assert subtle_result["links_added"] == [{"url": "/otro-destino", "label": "Servicios"}]
    assert subtle_result["links_removed"] == [{"url": "/servicios", "label": "Servicios"}]
    assert changed_result["mean_visual_difference_pct"] == 100
    assert changed_result["text_changes"] == [{"before": "Estudio Aurora", "after": "Lucky Harbor"}]


@pytest.mark.parametrize("options", [{"status": 503}, {"text": ""}, {"screenshot": False},
                                      {"extraction_error": "extraction_error"}])
def test_cannot_approve_an_incomplete_observation(tmp_path, options):
    with open_database(tmp_path / "monitor.sqlite3") as db:
        candidate = add_observation(db, tmp_path, "incomplete", **options)
        with pytest.raises(ValueError):
            approve_reference(db, tmp_path, candidate, "Encargada de prueba")
        assert read_versions(db, SITE.id) == []


def test_missing_capture_is_reported_even_with_reference(tmp_path):
    with open_database(tmp_path / "monitor.sqlite3") as db:
        first = add_observation(db, tmp_path, "normal")
        approve_reference(db, tmp_path, first, "Encargada de prueba")
        missing = add_observation(db, tmp_path, "faltante", screenshot=False)
        broken = add_observation(db, tmp_path, "extraccion", extraction_error="extraction_error")
        assert compare_evidence(db, tmp_path, missing)["state"] == "Fallo de captura"
        assert compare_evidence(db, tmp_path, broken)["state"] == "Fallo de extracción"

        (tmp_path / "captures" / f"{first}.png").unlink()
        actual = add_observation(db, tmp_path, "actual")
        assert compare_evidence(db, tmp_path, actual)["reason"] == "reference_capture_unavailable"
