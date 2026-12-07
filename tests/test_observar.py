import json
import socket
import struct
import threading
import time

import httpx2
import pytest
import uvicorn

playwright_api = pytest.importorskip("playwright.sync_api")

import observar as observe
from laboratorio import app
from sitios import Site
from persistencia import open_database


@pytest.fixture
def laboratory():
    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except playwright_api.Error as error:
            if "Executable doesn't exist" in str(error):
                pytest.skip("Instala Chromium headless para ejecutar las pruebas del navegador.")
            raise
        browser.close()
    app.state.mode = "normal"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def test_laboratory_collects_separate_browser_evidence(laboratory, tmp_path, monkeypatch):
    site = Site("lab", "Aurora", laboratory + "/", "Asesoría legal", "es", ("Aurora",))
    database = tmp_path / "monitor.sqlite3"
    cases = [
        ("normal", 200, "Estudio Jurídico Aurora", ["Nuestros servicios"]),
        ("legitimo", 200, "Nueva asesoría de marcas", ["Nuestros servicios", "Ver asesoría"]),
        ("sutil", 200, "Estudio Jurídico Aurora", ["Nuestros servicios"]),
        ("sustitucion", 200, "Lucky Harbor", ["View demo promotions"]),
        ("vacia", 200, "", []),
        ("503", 503, "Servicio temporalmente no disponible", []),
    ]
    with httpx2.Client() as client:
        for mode, status, text, labels in cases:
            client.post(f"{laboratory}/mode/{mode}", headers={"X-Lab-Control": "local"}).raise_for_status()
            result = observe.observe_site(database, site)
            assert result.navigation_error is result.extraction_error is result.capture_error is None
            assert result.status_code == status
            assert result.final_url == site.url
            if text:
                assert text in result.visible_text
            else:
                assert result.visible_text == ""
            assert [link["label"] for link in result.links] == labels
            screenshot = (tmp_path / result.screenshot_file).read_bytes()
            assert screenshot.startswith(b"\x89PNG\r\n\x1a\n")
            assert struct.unpack(">II", screenshot[16:24]) == (1365, 768)

        monkeypatch.setattr(observe, "REQUEST_TIMEOUT_MS", 500)
        client.post(f"{laboratory}/mode/demora", headers={"X-Lab-Control": "local"}).raise_for_status()
        timeout = observe.observe_site(database, site)
        assert timeout.navigation_error == "navigation_timeout"
        assert timeout.status_code is timeout.visible_text is timeout.screenshot_file is None

    with open_database(database) as db:
        assert db.execute("SELECT count(*) FROM checks").fetchone()[0] == 0
        evidence = db.execute("SELECT * FROM observations ORDER BY rowid").fetchall()
        assert len(evidence) == 7
        assert json.loads(evidence[0]["links"]) == [
            {"url": f"{laboratory}/servicios", "label": "Nuestros servicios"}
        ]
        assert evidence[2]["visible_text"] == evidence[0]["visible_text"]
        assert json.loads(evidence[2]["links"])[0]["url"] == f"{laboratory}/servicios-alternos"
        assert evidence[-1]["navigation_error"] == "navigation_timeout"


def test_records_capture_write_error_without_losing_extracted_text(tmp_path, monkeypatch):
    site = Site("lab", "Aurora", "http://127.0.0.1:8001/", "Asesoría legal", "es", ("Aurora",))

    def simulate_capture(observation):
        observation.visible_text = "Texto simulado"
        return b"screenshot"

    monkeypatch.setattr(observe, "collect_with_browser", simulate_capture)
    (tmp_path / "captures").write_text("Impide crear el directorio", encoding="utf-8")
    result = observe.observe_site(tmp_path / "monitor.sqlite3", site)
    assert result.visible_text == "Texto simulado"
    assert result.capture_error == "capture_write_error"
    assert result.screenshot_file is None
