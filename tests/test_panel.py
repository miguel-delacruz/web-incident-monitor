import json
from datetime import UTC, datetime

from fastapi.testclient import TestClient
import pytest

from comprobar_http import CheckResult
from adaptador_openrouter import RouterConfig
from main import create_app
from sitios import Site
from persistencia import open_database, save_check


SITE = Site("demo", "Estudio Jurídico Aurora", "http://127.0.0.1:8001/", "Asesoría legal", "es", ("Aurora",))
ORIGIN = {"Origin": "http://127.0.0.1"}


@pytest.fixture
def panel(tmp_path):
    db_path = tmp_path / "monitor.sqlite3"
    app = create_app(database=db_path, site_config=tmp_path / "sitios.json")
    with TestClient(app, base_url=ORIGIN["Origin"], client=("127.0.0.1", 42000)) as client:
        yield client, db_path


def save_evidence(database, observation_id, text):
    image = pytest.importorskip("PIL.Image")
    folder = database.parent / "captures"
    folder.mkdir(exist_ok=True)
    with image.new("RGB", (80, 60), "white") as capture:
        capture.save(folder / f"{observation_id}.png")
    with open_database(database) as db, db:
        db.execute("""
            INSERT INTO observations (id, site_id, observed_at_utc, requested_url, final_url, status_code,
                visible_text, links, screenshot_file) VALUES (?, ?, ?, ?, ?, 200, ?, ?, ?)
        """, (observation_id, SITE.id, datetime.now(UTC).isoformat(), SITE.url, SITE.url, text,
              json.dumps([{"url": SITE.url, "label": "Servicios"}]), f"captures/{observation_id}.png"))


def test_panel_is_local_and_health_keeps_working(panel):
    client, _ = panel
    assert client.get("/").status_code == 200
    assert client.get("/", headers={"Host": "example.test"}).status_code == 403
    assert client.get("/health").json() == {"status": "ok"}


def test_panel_reads_availability_and_content_separately(panel):
    client, database = panel
    with open_database(database) as db:
        save_check(db, SITE, CheckResult("2026-12-07T10:00:00+00:00", 10, 200, None))
    save_evidence(database, "actual", "Lucky Harbor <script>alert(123)</script>")

    home = client.get("/")
    assert "Disponible" in home.text
    assert "Datos antiguos" in home.text
    assert "Sin referencia" in home.text
    assert "Tiempo de respuesta" in home.text
    assert "10 ms" in home.text
    illustration = client.get("/assets/ilustracion-evidencia.png")
    assert illustration.headers["content-type"] == "image/png"
    assert "HTTP" in client.get("/sites/demo").text
    observation = client.get("/observations/actual")
    assert "Lucky Harbor &lt;script&gt;alert(123)&lt;/script&gt;" in observation.text
    assert "<script>alert(123)</script>" not in observation.text
    png = client.get("/observations/actual/capture")
    assert png.headers["content-type"] == "image/png"


def test_review_and_simulation_do_not_change_the_reference(panel):
    client, database = panel
    with open_database(database) as db:
        save_check(db, SITE, CheckResult(datetime.now(UTC).isoformat(), 10, 200, None))
    save_evidence(database, "ref", "Estudio Jurídico Aurora")
    save_evidence(database, "actual", "Lucky Harbor")

    denied = client.post("/observations/ref/approve", json={"reviewer": "Miguel"})
    assert denied.status_code == 403
    assert client.post("/observations/ref/approve", headers=ORIGIN, json={"reviewer": "Miguel"}).status_code == 200
    assert client.post("/observations/actual/analyze", headers=ORIGIN, json={}).status_code == 200
    assert client.post("/observations/actual/review", headers=ORIGIN, json={
        "reviewer": "Miguel", "decision": "Revisión realizada",
    }).status_code == 200
    observation = client.get("/observations/actual")
    assert "Alteración sospechosa · simulado" in observation.text
    assert "Revisión realizada" in observation.text
    assert "Referencia v1" in observation.text

    with open_database(database) as db:
        saved = db.execute("SELECT observation_id FROM reference_versions").fetchall()
        assert [row["observation_id"] for row in saved] == ["ref"]


def test_capture_endpoint_does_not_serve_another_path(panel):
    client, database = panel
    with open_database(database) as db:
        save_check(db, SITE, CheckResult(datetime.now(UTC).isoformat(), 10, 200, None))
    save_evidence(database, "actual", "Estudio Jurídico Aurora")
    with open_database(database) as db, db:
        db.execute("UPDATE observations SET screenshot_file = '../monitor.sqlite3' WHERE id = 'actual'")

    assert client.get("/observations/actual/capture").status_code == 404


def test_panel_requires_explicit_openrouter_action(panel, monkeypatch):
    client, database = panel
    with open_database(database) as db:
        save_check(db, SITE, CheckResult(datetime.now(UTC).isoformat(), 10, 200, None))
    save_evidence(database, "actual", "Lucky Harbor")
    with open_database(database) as db, db:
        db.execute("INSERT INTO sites SELECT 'laboratorio', name, url, activity, expected_language, identity_elements FROM sites WHERE id = ?", (SITE.id,))
        db.execute("UPDATE observations SET site_id = 'laboratorio' WHERE id = 'actual'")

    config = RouterConfig(model="example/vision", provider="example", api_key="test-only")
    monkeypatch.setattr("panel.read_router_config", lambda: config)
    seen = []

    def fake_analysis(database, observation_id, *, config=None):
        seen.append(config)
        return {"state": "Analizado"}

    monkeypatch.setattr("analizar.analyze_observation", fake_analysis)
    assert client.post("/observations/actual/analyze", headers=ORIGIN, json={}).status_code == 200
    assert client.post("/observations/actual/analyze", headers=ORIGIN, json={"source": "openrouter"}).status_code == 200
    assert seen == [None, config]
