import json
import sqlite3
from dataclasses import replace

import httpx2
import pytest

from comprobar_http import CheckResult, check_url
from monitor import main
from sitios import Site, load_sites
from persistencia import open_database, recent_checks, save_check


PROFILE = {
    "id": "demo",
    "name": "Demo",
    "url": "https://demo.example/",
    "activity": "Pruebas locales",
    "expected_language": "es",
    "identity_elements": ["Nombre de la marca"],
}


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [PROFILE] * 4,
        [PROFILE, PROFILE],
        [{**PROFILE, "url": "ftp://example.test"}],
        [{**PROFILE, "url": "https://user:pass@example.test"}],
        [{**PROFILE, "expected_language": ""}],
        [{**PROFILE, "identity_elements": "Demo"}],
    ],
)
def test_rejects_invalid_configuration(tmp_path, entries):
    config = tmp_path / "sitios.json"
    config.write_text(json.dumps(entries), encoding="utf-8")

    with pytest.raises(ValueError):
        load_sites(config)


def test_history_survives_reopening_and_keeps_original_url(tmp_path):
    database = tmp_path / "monitor.sqlite3"
    site = Site(**{**PROFILE, "identity_elements": ("Nombre de la marca",)})
    other = replace(site, id="otro")
    updated = replace(site, url="https://new.example/")
    success = CheckResult("2026-12-06T10:00:00.000+00:00", 12.5, 200, None)
    failed = CheckResult("2026-12-06T10:01:00.000+00:00", 35.1, 503, "http_status")
    timeout = CheckResult("2026-12-06T10:02:00.000+00:00", 5004.4, None, "timeout")

    with open_database(database) as db:
        save_check(db, site, success)
        save_check(db, updated, timeout)
        save_check(db, updated, failed)
        save_check(db, other, timeout)

    with open_database(database) as db:
        rows = recent_checks(db, site.id, limit=3)
        profile = db.execute("SELECT * FROM sites WHERE id = ?", (site.id,)).fetchone()
        assert recent_checks(db, site.id, limit=1) == rows[:1]
        assert recent_checks(db, "desconocido") == []

    assert [row["status_code"] for row in rows] == [None, 503, 200]
    assert [row["error"] for row in rows] == ["timeout", "http_status", None]
    assert rows[-1]["url"] == site.url
    assert rows[-1]["checked_at_utc"] == success.checked_at_utc
    assert rows[-1]["duration_ms"] == success.duration_ms
    assert profile["url"] == updated.url
    assert profile["expected_language"] == "es"
    assert json.loads(profile["identity_elements"]) == ["Nombre de la marca"]


def test_failed_write_rolls_back_profile(tmp_path):
    site = Site(**{**PROFILE, "identity_elements": ("Nombre de la marca",)})
    invalid = CheckResult("2026-12-06T10:00:00.000+00:00", float("nan"), None, "timeout")

    with open_database(tmp_path / "monitor.sqlite3") as db:
        with pytest.raises(sqlite3.IntegrityError):
            save_check(db, site, invalid)
        assert db.execute("SELECT count(*) FROM sites").fetchone()[0] == 0


def test_cli_saves_http_failure_and_reads_it_without_a_configuration(tmp_path, monkeypatch, capsys):
    config = tmp_path / "sitios.json"
    config.write_text(json.dumps([PROFILE]), encoding="utf-8")
    database = ["--db", str(tmp_path / "monitor.sqlite3")]

    def simulated_check(url, *, restrict_redirect_origin):
        assert url == PROFILE["url"]
        assert restrict_redirect_origin
        transport = httpx2.MockTransport(lambda request: httpx2.Response(503))
        return check_url(url, transport=transport, restrict_redirect_origin=restrict_redirect_origin)

    monkeypatch.setattr("monitor.check_url", simulated_check)
    assert main([*database, "check", "demo", "--config", str(config)]) == 1
    result = json.loads(capsys.readouterr().out)

    assert main([*database, "history", "demo", "--limit", "1"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["id"] == result["id"]
    assert rows[0]["status_code"] == result["status_code"] == 503


def test_configured_check_blocks_cross_origin_redirect_before_request():
    def redirect(request):
        assert request.url.host == "demo.example"
        return httpx2.Response(302, headers={"Location": "https://elsewhere.example/"})

    result = check_url(
        PROFILE["url"], transport=httpx2.MockTransport(redirect), restrict_redirect_origin=True
    )

    assert result.status_code is None
    assert result.error == "redirect_outside_origin"


@pytest.mark.parametrize(
    ("restricted", "destination"), [(True, "/ready"), (False, "https://elsewhere.example/ready")]
)
def test_follows_allowed_redirects(restricted, destination):
    def redirect(request):
        if request.url.path == "/":
            return httpx2.Response(302, headers={"Location": destination})
        return httpx2.Response(200)

    result = check_url(
        PROFILE["url"], transport=httpx2.MockTransport(redirect), restrict_redirect_origin=restricted
    )

    assert result.status_code == 200
    assert result.error is None
