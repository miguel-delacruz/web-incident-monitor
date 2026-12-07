import argparse
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep

from comprobar_http import check_url
from sitios import Site, can_observe, load_sites
from persistencia import ProcessLockBusy, database_process_lock, open_database, save_check

CHECK_INTERVAL_SECONDS = 60
LAB_INTERVAL_SECONDS = 5
CAPTURE_INTERVAL = timedelta(minutes=30)


class WorkerAlreadyRunning(RuntimeError):
    pass


@contextmanager
def worker_lock(database: Path) -> Iterator[None]:
    try:
        with database_process_lock(database, "worker"):
            yield
    except ProcessLockBusy as error:
        raise WorkerAlreadyRunning("Ya hay un worker activo para esta base.") from error


def capture_if_due(database: Path, db: sqlite3.Connection, site: Site) -> None:
    last = db.execute("""
        SELECT max(observed_at_utc) FROM observations WHERE site_id = ? AND requested_url = ?
    """, (site.id, site.url)).fetchone()[0]
    if last and datetime.now(UTC) - datetime.fromisoformat(last) < CAPTURE_INTERVAL:
        return

    from observar import observe_site

    try:
        observation = observe_site(database, site)
    except ProcessLockBusy:
        return
    print(f"{site.id} | observación programada {observation.id}", flush=True)


def run_worker(
    database: Path, sites: Collection[Site], *, once: bool = False, captures: bool = False,
    lab_only: bool = False,
) -> None:
    if lab_only and (not sites or any(site.id != "laboratorio" or not can_observe(site.url) for site in sites)):
        raise ValueError("El intervalo de cinco segundos solo se permite para el laboratorio local o interno.")
    with worker_lock(database), open_database(database) as db:
        while True:
            for site in sites:
                result = check_url(site.url, restrict_redirect_origin=True)
                check_id = save_check(db, site, result)
                outcome = result.error or "ok"
                print(f"{site.id} | comprobación {check_id} | HTTP {result.status_code} | {outcome}", flush=True)
                if captures and can_observe(site.url):
                    capture_if_due(database, db, site)
            if once:
                return
            sleep(LAB_INTERVAL_SECONDS if lab_only else CHECK_INTERVAL_SECONDS)


def main() -> int:
    parser = argparse.ArgumentParser(description="Comprueba los sitios configurados periódicamente.")
    parser.add_argument("--db", type=Path, default=Path("data/monitor.sqlite3"))
    parser.add_argument("--config", type=Path, default=Path("data/sitios.json"))
    parser.add_argument("--site", help="Ejecuta el worker solo para este identificador.")
    parser.add_argument("--once", action="store_true", help="Ejecuta una ronda y termina.")
    parser.add_argument("--capturas", action="store_true", help="Toma capturas cada 30 minutos en objetivos compatibles.")
    parser.add_argument("--intervalo-laboratorio", action="store_true", help="Usa cinco segundos solo con el laboratorio.")
    args = parser.parse_args()

    try:
        sites = load_sites(args.config)
        if args.site is not None:
            if args.site not in sites:
                parser.error("El identificador no figura en la configuración de sitios.")
            sites = {args.site: sites[args.site]}
        run_worker(args.db, sites.values(), once=args.once, captures=args.capturas, lab_only=args.intervalo_laboratorio)
    except KeyboardInterrupt:
        return 0
    except (WorkerAlreadyRunning, ValueError) as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error):
        parser.exit(2, "No se pudo abrir o actualizar la base SQLite. Revisa la ruta y los permisos.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
