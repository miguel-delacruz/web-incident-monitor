from fastapi.testclient import TestClient

from laboratorio import app


def test_only_explicit_lab_control_can_change_the_page():
    app.state.mode = "normal"
    with TestClient(app) as client:
        assert client.post("/mode/503").status_code == 422
        assert client.post("/mode/503", headers={"X-Lab-Control": "other"}).status_code == 403
        assert client.post("/mode/incorrecto", headers={"X-Lab-Control": "local"}).status_code == 422
        response = client.get("/")
    assert response.status_code == 200
    assert "Estudio Jurídico Aurora" in response.text
