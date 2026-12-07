import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from check_http import CheckResult
from sites import Site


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
        """)
        yield db


def save_check(db: sqlite3.Connection, site: Site, result: CheckResult) -> int:
    # El perfil y su comprobación se guardan juntos o se revierten juntos.
    with db:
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
        cursor = db.execute("""
            INSERT INTO checks (site_id, url, checked_at_utc, duration_ms, status_code, error)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            site.id, site.url, result.checked_at_utc, result.duration_ms,
            result.status_code, result.error,
        ))
        return cursor.lastrowid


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
