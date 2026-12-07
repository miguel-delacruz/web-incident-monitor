import sqlite3

FAILURES_TO_OPEN = 2
SUCCESSES_TO_CLOSE = 2


def apply_incident_rules(
    db: sqlite3.Connection, site_id: str, check_id: int, *, failed: bool
) -> None:
    incident = db.execute("""
        SELECT id, confirmation_check_id
        FROM incidents
        WHERE site_id = ? AND recovery_check_id IS NULL
    """, (site_id,)).fetchone()

    if incident is None and failed:
        last_checks = db.execute("""
            SELECT id, error FROM checks
            WHERE site_id = ?
            ORDER BY id DESC LIMIT ?
        """, (site_id, FAILURES_TO_OPEN)).fetchall()
        if len(last_checks) == FAILURES_TO_OPEN and all(row["error"] is not None for row in last_checks):
            db.execute("""
                INSERT INTO incidents (site_id, first_failure_check_id, confirmation_check_id)
                VALUES (?, ?, ?)
            """, (site_id, last_checks[-1]["id"], check_id))

    if incident is not None and not failed:
        last_checks = db.execute("""
            SELECT error FROM checks
            WHERE site_id = ? AND id > ?
            ORDER BY id DESC LIMIT ?
        """, (site_id, incident["confirmation_check_id"], SUCCESSES_TO_CLOSE)).fetchall()
        if len(last_checks) == SUCCESSES_TO_CLOSE and all(row["error"] is None for row in last_checks):
            db.execute("""
                UPDATE incidents SET recovery_check_id = ? WHERE id = ?
            """, (check_id, incident["id"]))


def list_incidents(db: sqlite3.Connection, site_id: str) -> list[dict]:
    rows = db.execute("""
        SELECT incidents.id, incidents.site_id, first_failure_check_id,
               confirmation_check_id, recovery_check_id,
               failure.checked_at_utc AS first_failure_at_utc,
               confirmation.checked_at_utc AS confirmed_at_utc,
               recovery.checked_at_utc AS recovered_at_utc, evidence.id AS evidence_id
        FROM incidents
        JOIN checks AS failure ON failure.id = first_failure_check_id
        JOIN checks AS confirmation ON confirmation.id = confirmation_check_id
        LEFT JOIN checks AS recovery ON recovery.id = recovery_check_id
        JOIN checks AS evidence ON evidence.site_id = incidents.site_id
            AND evidence.id >= first_failure_check_id
            AND (recovery_check_id IS NULL OR evidence.id < recovery_check_id)
            AND evidence.error IS NOT NULL
        WHERE incidents.site_id = ?
        ORDER BY incidents.id DESC, evidence.id
    """, (site_id,))

    results = {}
    for row in rows:
        incident = dict(row)
        evidence_id = incident.pop("evidence_id")
        entry = results.setdefault(incident["id"], {**incident, "failed_check_ids": []})
        entry["failed_check_ids"].append(evidence_id)
    return list(results.values())
