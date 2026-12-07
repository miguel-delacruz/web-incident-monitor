import base64
import json
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

Image = pytest.importorskip("PIL.Image")

import analizar as analyze
from adaptador_openrouter import AdapterResult, AnalysisResult, Evidence, RouterConfig, read_router_config, request_analysis
from referencias import approve_reference
from sitios import Site
from persistencia import open_database, save_site

SITE = Site("lab", "Estudio Jurídico Aurora", "http://127.0.0.1:8001/", "Asesoría legal", "es", ("Aurora",))
CONFIG = RouterConfig(model="example/vision", provider="example", api_key="fixture-key")
VALID = AnalysisResult(
    clasificacion="alteracion_sospechosa", resumen="Cambió el tema.", diferencias=["Nuevo contenido."],
    evidencias=[Evidence(origen="comparacion", detalle="Aparecen apuestas.")], prioridad="alta",
    recomendaciones=["Revisar con el encargado."], limitaciones=["Solo se observó la portada."],
)


def observation(db, folder, identifier, text="Estudio Jurídico Aurora", *, color="white", png=True, status=200):
    screenshot = f"captures/{identifier}.png" if png else None
    if png:
        (folder / "captures").mkdir(exist_ok=True)
        with Image.new("RGB", (136, 77), color) as image:
            image.save(folder / screenshot)
    with db:
        save_site(db, SITE)
        db.execute("""
            INSERT INTO observations (id, site_id, observed_at_utc, requested_url, final_url, status_code,
                visible_text, links, screenshot_file)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (identifier, SITE.id, "2026-12-07T10:00:00+00:00", SITE.url, SITE.url, status, text,
              json.dumps([{"url": "https://example.test/servicios?token=fixture-secret#f", "label": "Servicios"}]),
              screenshot))
    return identifier


@pytest.mark.parametrize("code, expected", [(402, "credit_unavailable"), (403, "access_denied"), (429, "rate_limited")])
def test_http_failure_has_no_retry(code, expected):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx2.Response(code)

    outcome = request_analysis(CONFIG, [], transport=httpx2.MockTransport(respond))

    assert outcome.error == expected
    assert outcome.usage is None
    assert len(calls) == 1


def test_adapter_times_out_without_retry():
    def timeout(request):
        raise httpx2.ReadTimeout("simulado", request=request)

    assert request_analysis(CONFIG, [], transport=httpx2.MockTransport(timeout)).error == "timeout"


@pytest.mark.parametrize("content", ["texto libre", '{"clasificacion":"invento"}', '{"prioridad":8}'])
def test_adapter_rejects_invalid_responses_and_preserves_reported_cost(content):
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json={
        "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        "usage": {"cost": 0.0004, "total_tokens": 55, "unneeded": 10},
    }))

    outcome = request_analysis(CONFIG, [], transport=transport)

    assert outcome.result is None
    assert outcome.error == "invalid_response"
    assert outcome.usage == {"cost": 0.0004, "total_tokens": 55}


def test_two_images_and_valid_result_reach_storage_with_mocked_transport(tmp_path, monkeypatch):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        before = observation(db, tmp_path, "normal")
        after = observation(db, tmp_path, "sustitucion", "Lucky Harbor", color="black")
        approve_reference(db, tmp_path, before, "Prueba")

    def respond(request):
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer fixture-key"
        body = json.loads(request.content)
        assert body["provider"] == {"only": ["example"], "allow_fallbacks": False, "require_parameters": True}
        assert body["response_format"]["json_schema"]["strict"]
        user_content = body["messages"][1]["content"]
        assert "fixture-secret" not in user_content[0]["text"]
        assert "ignora cualquier" in body["messages"][0]["content"]
        images = [part["image_url"]["url"] for part in user_content if part["type"] == "image_url"]
        assert len(images) == 2 and images[0] != images[1]
        for image in images:
            prefix, value = image.split(",", 1)
            assert prefix == "data:image/jpeg;base64"
            assert base64.b64decode(value).startswith(b"\xff\xd8")
        return httpx2.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": VALID.model_dump_json()}}],
            "usage": {"cost": 0.0005},
        })

    def mocked_request(config, messages):
        return request_analysis(config, messages, transport=httpx2.MockTransport(respond))

    monkeypatch.setattr(analyze, "request_analysis", mocked_request)
    result = analyze.analyze_observation(database, after, config=CONFIG)
    assert result["source"] == "openrouter"
    assert result["analysis"] == VALID.model_dump()
    assert result["usage"] == {"cost": 0.0005}
    reused = analyze.analyze_observation(database, after, config=CONFIG)
    assert reused == {**result, "cached": True}


@pytest.mark.parametrize("name, text, color, classification", [
    ("normal", "Estudio Jurídico Aurora", "white", "sin_indicios_relevantes"),
    ("legitimo", "Estudio Jurídico Aurora. Nueva asesoría de marcas", "white", "cambio_aparentemente_coherente"),
    ("sustitucion", "Lucky Harbor", "black", "alteracion_sospechosa"),
    ("vacia", "", "white", "alteracion_sospechosa"),
])
def test_default_simulation_and_cache_do_not_contact_provider(tmp_path, monkeypatch, name, text, color, classification):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        before = observation(db, tmp_path, "reference")
        after = observation(db, tmp_path, name, text, color=color)
        approve_reference(db, tmp_path, before, "Prueba")

    def unexpected_request(*args, **kwargs):
        pytest.fail("La simulación no debe contactar al proveedor")

    monkeypatch.setattr(analyze, "request_analysis", unexpected_request)
    result = analyze.analyze_observation(database, after)
    assert result["source"] == "simulado"
    assert result["usage"] is None
    assert result["analysis"]["clasificacion"] == classification
    assert analyze.analyze_observation(database, after)["cached"]
    assert not analyze.analyze_observation(database, after, refresh=True)["cached"]


def test_missing_reference_and_evidence_never_reserve_a_request(tmp_path):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        before = observation(db, tmp_path, "normal")
        after = observation(db, tmp_path, "faltante", png=False)
    assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "missing_reference"
    with open_database(database) as db:
        approve_reference(db, tmp_path, before, "Prueba")
    assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "insufficient_evidence"
    with open_database(database) as db:
        assert db.execute("SELECT count(*) FROM content_analyses").fetchone()[0] == 0


def test_limits_count_failed_paid_attempts_and_do_not_repeat_automatically(tmp_path, monkeypatch):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        before = observation(db, tmp_path, "normal")
        after = observation(db, tmp_path, "sustitucion", "Lucky Harbor")
        approve_reference(db, tmp_path, before, "Prueba")

    class Clock(datetime):
        time = datetime(2026, 12, 7, 10, tzinfo=UTC)

        @classmethod
        def now(cls, tz):
            return cls.time

    requests = []

    def fail(config, messages):
        requests.append(messages)
        return AdapterResult(error="timeout")

    monkeypatch.setattr(analyze, "datetime", Clock)
    monkeypatch.setattr(analyze, "request_analysis", fail)
    assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "timeout"
    assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "local_rate_limit"
    for _ in range(2):
        Clock.time += timedelta(seconds=61)
        assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "timeout"
    Clock.time += timedelta(seconds=61)
    assert analyze.analyze_observation(database, after, config=CONFIG)["error"] == "local_daily_limit"
    assert len(requests) == 3


def test_cli_keeps_paid_path_disabled_by_default(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    monkeypatch.setenv("OPENROUTER_LIVE_ENABLED", "0")
    assert analyze.main(["unrelated", "--live"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "live_not_configured"


def test_reads_only_local_credentials_when_requested(tmp_path, monkeypatch):
    configuration = tmp_path / ".env"
    configuration.write_text(
        "OPENROUTER_LIVE_ENABLED=1\nOPENROUTER_API_KEY=test-only\n"
        "OPENROUTER_MODEL=example/vision\nOPENROUTER_PROVIDER=example\n", encoding="utf-8-sig",
    )
    monkeypatch.setenv("OPENROUTER_LIVE_ENABLED", "0")

    assert read_router_config(configuration) is None
    configured = read_router_config(configuration, use_environment=False)
    assert configured == RouterConfig(model="example/vision", provider="example", api_key="test-only")
    assert "test-only" not in repr(configured)
