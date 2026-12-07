import argparse
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from comprobar_http import check_url
from incidentes import list_incidents
from sitios import load_sites
from persistencia import open_database, recent_checks, save_check


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Guarda y consulta comprobaciones por sitio.")
    parser.add_argument("--db", type=Path, default=Path("data/monitor.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="Comprueba un sitio configurado y guarda el resultado.")
    check.add_argument("site_id")
    check.add_argument("--config", type=Path, default=Path("data/sitios.json"))

    history = commands.add_parser("history", help="Consulta los últimos resultados guardados.")
    history.add_argument("site_id")
    history.add_argument("--limit", type=int, default=5)

    incidents = commands.add_parser("incidents", help="Consulta los incidentes y sus evidencias.")
    incidents.add_argument("site_id")
    args = parser.parse_args(argv)

    try:
        if args.command == "incidents":
            with open_database(args.db) as db:
                rows = list_incidents(db, args.site_id)
            print(json.dumps(rows, indent=2))
            return 0

        if args.command == "history":
            with open_database(args.db) as db:
                rows = recent_checks(db, args.site_id, limit=args.limit)
            print(json.dumps(rows, indent=2))
            return 0

        sites = load_sites(args.config)
        if args.site_id not in sites:
            parser.error("El identificador no figura en la configuración de sitios.")
        site = sites[args.site_id]
        result = check_url(site.url, restrict_redirect_origin=True)
        with open_database(args.db) as db:
            check_id = save_check(db, site, result)
    except ValueError as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error):
        parser.exit(2, "No se pudo abrir o actualizar la base SQLite. Revisa la ruta y los permisos.\n")

    ok = result.error is None
    print(json.dumps({"id": check_id, "site_id": site.id, "ok": ok, **asdict(result)}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
