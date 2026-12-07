import json
import sqlite3
from dataclasses import replace

import httpx2
import pytest

import monitor_periodico as worker
from comprobar_http import CheckResult, check_url
from incidentes import list_incidents
from monitor import main
from sitios import Site
from persistencia import open_database, recent_checks, save_check


SITE = Site("local", "Local", "http://127.0.0.1:8000/health", "Pruebas", "es", ("Monitor",))
OK = (200, None)
FAIL = (503, "http_status")
TIMEOUT = (None, "timeout")


def record(db, minute, outcome, site=SITE):
    status_code, error = outcome
    return save_check(db, site, CheckResult(f"2026-12-07T10:{minute:02d}:00.000+00:00", 1.0, status_code, error))


def test_confirmations_survive_restarting_without_filling_the_gap(tmp_path, capsys):
    database = tmp_path / "monitor.sqlite3"
    with open_database(database) as db:
        first = record(db, 0, FAIL)
        assert list_incidents(db, SITE.id) == []

    with open_database(database) as db:
        confirmed = record(db, 20, TIMEOUT)
        repeated = record(db, 21, FAIL)
        record(db, 22, OK)
        interrupted = record(db, 23, FAIL)
        record(db, 24, OK)
        incident, = list_incidents(db, SITE.id)
        assert incident["recovery_check_id"] is None
        assert incident["confirmation_check_id"] == confirmed
        assert incident["failed_check_ids"] == [first, confirmed, repeated, interrupted]

    with open_database(database) as db:
        recovery = record(db, 50, OK)
        assert len(recent_checks(db, SITE.id, limit=30)) == 7
        new_failure = record(db, 51, TIMEOUT)
        new_confirmation = record(db, 52, FAIL)

    assert main(["--db", str(database), "incidents", SITE.id]) == 0
    new, closed = json.loads(capsys.readouterr().out)
    assert new["failed_check_ids"] == [new_failure, new_confirmation]
    assert closed["failed_check_ids"] == [first, confirmed, repeated, interrupted]
    assert closed["first_failure_at_utc"] == "2026-12-07T10:00:00.000+00:00"
    assert closed["confirmed_at_utc"] == "2026-12-07T10:20:00.000+00:00"
    assert closed["recovery_check_id"] == recovery
    assert closed["recovered_at_utc"] == "2026-12-07T10:50:00.000+00:00"


def test_failures_must_be_consecutive_and_belong_to_the_same_site(tmp_path):
    with open_database(tmp_path / "monitor.sqlite3") as db:
        other = replace(SITE, id="otro")
        record(db, 0, FAIL)
        record(db, 1, FAIL, other)
        record(db, 2, OK)
        record(db, 3, FAIL)
        assert list_incidents(db, SITE.id) == []
        assert list_incidents(db, other.id) == []


def test_transition_failure_rolls_back_its_check(tmp_path, monkeypatch):
    with open_database(tmp_path / "monitor.sqlite3") as db:
        first = record(db, 0, FAIL)

        def unavailable(*args, **kwargs):
            raise sqlite3.OperationalError("Fallo simulado al guardar el incidente")

        monkeypatch.setattr("persistencia.apply_incident_rules", unavailable)
        with pytest.raises(sqlite3.OperationalError):
            record(db, 1, FAIL)
        assert [row["id"] for row in recent_checks(db, SITE.id)] == [first]


def test_worker_keeps_one_instance_per_database(tmp_path):
    database = tmp_path / "monitor.sqlite3"
    with worker.worker_lock(database), open_database(database) as db:
        record(db, 0, OK)
        with pytest.raises(worker.WorkerAlreadyRunning), worker.worker_lock(database):
            pytest.fail("El segundo worker obtuvo el bloqueo")

    with worker.worker_lock(database):
        pass


def test_worker_records_http_results_between_rounds(tmp_path, monkeypatch):
    database = tmp_path / "monitor.sqlite3"
    statuses = iter([503, 503])
    pauses = []

    def simulated_check(url, *, restrict_redirect_origin):
        assert url == SITE.url
        assert restrict_redirect_origin
        return check_url(url, transport=httpx2.MockTransport(lambda request: httpx2.Response(next(statuses))))

    def pause(seconds):
        pauses.append(seconds)
        if len(pauses) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(worker, "check_url", simulated_check)
    monkeypatch.setattr(worker, "sleep", pause)
    with pytest.raises(KeyboardInterrupt):
        worker.run_worker(database, [SITE])

    with open_database(database) as db:
        incident, = list_incidents(db, SITE.id)
        assert incident["failed_check_ids"] == [1, 2]
    assert pauses == [60, 60]


def test_optional_capture_respects_last_saved_observation(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    pytest.importorskip("playwright.sync_api")
    database = tmp_path / "monitor.sqlite3"
    calls = []

    def record_capture(path, site):
        calls.append((path, site.id))
        return SimpleNamespace(id="observacion-simulada")

    monkeypatch.setattr("observar.observe_site", record_capture)
    with open_database(database) as db:
        record(db, 0, OK)
        with db:
            db.execute("""
                INSERT INTO observations (id, site_id, observed_at_utc, requested_url, links)
                VALUES ('previa', ?, ?, ?, '[]')
            """, (SITE.id, (datetime.now(UTC) - timedelta(minutes=29)).isoformat(), SITE.url))
        worker.capture_if_due(database, db, SITE)
        assert calls == []
        with db:
            db.execute("UPDATE observations SET observed_at_utc = ? WHERE id = 'previa'",
                       ((datetime.now(UTC) - timedelta(minutes=31)).isoformat(),))
        worker.capture_if_due(database, db, SITE)
    assert calls == [(database, SITE.id)]
