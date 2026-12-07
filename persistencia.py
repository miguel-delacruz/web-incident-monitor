import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from comprobar_http import CheckResult
from incidentes import apply_incident_rules
from sitios import Site


class ProcessLockBusy(RuntimeError):
    pass


@contextmanager
def database_process_lock(database: Path, role: str) -> Iterator[None]:
    database = database.resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    # El archivo auxiliar deja libre la base principal durante cada operación de red.
    lock_path = database.with_name(f"{database.name}-{role}-lock")
    with closing(sqlite3.connect(lock_path, timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise ProcessLockBusy from error
            raise
        yield


@contextmanager
def open_database(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sites (
                id TEXT PRIMARY KEY NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                activity TEXT NOT NULL,
                expected_language TEXT NOT NULL,
                identity_elements TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY,
                site_id TEXT NOT NULL REFERENCES sites(id),
                url TEXT NOT NULL,
                checked_at_utc TEXT NOT NULL,
                duration_ms REAL NOT NULL,
                status_code INTEGER,
                error TEXT
            );

            CREATE INDEX IF NOT EXISTS checks_by_site_and_time
                ON checks (site_id, checked_at_utc DESC, id DESC);

            CREATE INDEX IF NOT EXISTS checks_by_site_and_id
                ON checks (site_id, id);

            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY,
                site_id TEXT NOT NULL REFERENCES sites(id),
                first_failure_check_id INTEGER NOT NULL REFERENCES checks(id),
                confirmation_check_id INTEGER NOT NULL REFERENCES checks(id),
                recovery_check_id INTEGER REFERENCES checks(id)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS one_open_incident_per_site
                ON incidents (site_id) WHERE recovery_check_id IS NULL;

            CREATE TABLE IF NOT EXISTS observations (
                id TEXT PRIMARY KEY NOT NULL,
                site_id TEXT NOT NULL REFERENCES sites(id),
                observed_at_utc TEXT NOT NULL,
                requested_url TEXT NOT NULL,
                final_url TEXT,
                status_code INTEGER,
                visible_text TEXT,
                links TEXT NOT NULL,
                screenshot_file TEXT,
                navigation_error TEXT,
                extraction_error TEXT,
                capture_error TEXT
            );

            CREATE TABLE IF NOT EXISTS reference_versions (
                site_id TEXT NOT NULL REFERENCES sites(id),
                version INTEGER NOT NULL,
                observation_id TEXT NOT NULL REFERENCES observations(id),
                approved_at_utc TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                profile TEXT NOT NULL,
                PRIMARY KEY (site_id, version)
            );

            CREATE TABLE IF NOT EXISTS content_analyses (
                id INTEGER PRIMARY KEY,
                observation_id TEXT NOT NULL REFERENCES observations(id),
                site_id TEXT NOT NULL,
                reference_version INTEGER NOT NULL,
                fingerprint TEXT NOT NULL,
                source TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                started_at_utc TEXT NOT NULL,
                state TEXT NOT NULL,
                result TEXT,
                error TEXT,
                usage TEXT,
                FOREIGN KEY (site_id, reference_version) REFERENCES reference_versions(site_id, version)
            );

            CREATE INDEX IF NOT EXISTS analyses_by_input ON content_analyses (fingerprint, id DESC);
            CREATE INDEX IF NOT EXISTS analyses_by_source_and_time ON content_analyses (source, started_at_utc);

            CREATE TABLE IF NOT EXISTS content_reviews (
                id INTEGER PRIMARY KEY,
                observation_id TEXT NOT NULL REFERENCES observations(id),
                decision TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                reviewed_at_utc TEXT NOT NULL
            );
        """)
        yield db


def save_site(db: sqlite3.Connection, site: Site) -> None:
    db.execute("""
        INSERT INTO sites (id, name, url, activity, expected_language, identity_elements)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name,
            url = excluded.url,
            activity = excluded.activity,
            expected_language = excluded.expected_language,
            identity_elements = excluded.identity_elements
    """, (
        site.id, site.name, site.url, site.activity, site.expected_language,
        json.dumps(site.identity_elements, ensure_ascii=False),
    ))


def save_check(db: sqlite3.Connection, site: Site, result: CheckResult) -> int:
    # El perfil, su comprobación y la transición se confirman juntos.
    with db:
        save_site(db, site)
        cursor = db.execute("""
            INSERT INTO checks (site_id, url, checked_at_utc, duration_ms, status_code, error)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            site.id, site.url, result.checked_at_utc, result.duration_ms,
            result.status_code, result.error,
        ))
        check_id = cursor.lastrowid
        apply_incident_rules(db, site.id, check_id, failed=result.error is not None)
        return check_id


def recent_checks(db: sqlite3.Connection, site_id: str, *, limit: int = 5) -> list[dict]:
    if not 1 <= limit <= (1 << 63) - 1:
        raise ValueError("El límite debe ser un entero positivo que SQLite pueda representar.")
    rows = db.execute("""
        SELECT id, site_id, url, checked_at_utc, duration_ms, status_code, error
        FROM checks
        WHERE site_id = ?
        ORDER BY checked_at_utc DESC, id DESC
        LIMIT ?
    """, (site_id, limit))
    return [dict(row) for row in rows]
