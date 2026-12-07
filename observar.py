import argparse
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import Error, Page, Route, TimeoutError, sync_playwright

from sitios import Site, can_observe, load_sites
from persistencia import ProcessLockBusy, database_process_lock, open_database, save_site

VIEWPORT = {"width": 1365, "height": 768}
NAVIGATION_TIMEOUT_MS = 4_000
REQUEST_TIMEOUT_MS = 3_000
EVIDENCE_TIMEOUT_MS = 3_000


@dataclass
class Observation:
    id: str
    site_id: str
    observed_at_utc: str
    requested_url: str
    final_url: str | None = None
    status_code: int | None = None
    visible_text: str | None = None
    links: list[dict[str, str]] = field(default_factory=list)
    screenshot_file: str | None = None
    navigation_error: str | None = None
    extraction_error: str | None = None
    capture_error: str | None = None


def navigate_and_collect(page: Page, observation: Observation) -> bytes | None:
    try:
        response = page.goto(observation.requested_url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
    except TimeoutError:
        observation.navigation_error = "navigation_timeout"
        return None
    except Error:
        observation.navigation_error = observation.navigation_error or "navigation_error"
        return None

    observation.final_url = page.url
    observation.status_code = response.status if response else None

    try:
        evidence = page.locator("body").evaluate(r"""body => {
            const normalize = value => value.replace(/\s+/g, " ").trim();
            const links = new Map();
            for (const anchor of body.querySelectorAll("a[href]")) {
                const url = anchor.href;
                if (!/^https?:\/\//i.test(url) || url.length > 2048 || links.has(url)) continue;
                if (!anchor.getClientRects().length || getComputedStyle(anchor).visibility !== "visible") continue;
                links.set(url, {url, label: normalize(anchor.innerText).slice(0, 160)});
                if (links.size === 30) break;
            }
            return {text: normalize(body.innerText).slice(0, 6000), links: [...links.values()]};
        }""", timeout=EVIDENCE_TIMEOUT_MS)
        observation.visible_text = evidence["text"]
        observation.links = evidence["links"]
    except Error:
        observation.extraction_error = "extraction_error"

    try:
        return page.screenshot(full_page=False, animations="disabled", scale="css", timeout=EVIDENCE_TIMEOUT_MS)
    except Error:
        observation.capture_error = "capture_error"
        return None


def collect_with_browser(observation: Observation) -> bytes | None:
    target = urlsplit(observation.requested_url)
    if not can_observe(observation.requested_url):
        raise ValueError("La observación requiere un objetivo HTTP local o el laboratorio interno configurado.")

    def restrict_request(route: Route) -> None:
        url = urlsplit(route.request.url)
        if url.scheme != target.scheme or url.netloc != target.netloc or route.request.method != "GET":
            route.abort()
            return
        try:
            response = route.fetch(max_redirects=0, timeout=REQUEST_TIMEOUT_MS)
        except TimeoutError:
            if route.request.is_navigation_request() and route.request.url == observation.requested_url:
                observation.navigation_error = "navigation_timeout"
            route.abort()
            return
        except Error:
            route.abort()
            return
        # No dejar que Chromium siga un destino que Playwright no haya autorizado.
        if 300 <= response.status < 400 and "location" in response.headers:
            route.abort()
        else:
            route.fulfill(response=response)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, timeout=10_000)
            try:
                context = browser.new_context(
                    viewport=VIEWPORT, device_scale_factor=1, service_workers="block", accept_downloads=False
                )
                context.route("**/*", restrict_request)
                context.route_web_socket("**/*", lambda socket: socket.close())
                return navigate_and_collect(context.new_page(), observation)
            finally:
                browser.close()
    except Error:
        observation.navigation_error = observation.navigation_error or "browser_error"
        return None


def observe_site(database: Path, site: Site) -> Observation:
    observation = Observation(uuid4().hex, site.id, datetime.now(UTC).isoformat(timespec="milliseconds"), site.url)
    with database_process_lock(database, "observer"):
        screenshot = collect_with_browser(observation)
        saved_file = None
        try:
            if screenshot is not None:
                filename = Path("captures") / f"{observation.id}.png"
                path = database.parent / filename
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as image:
                        saved_file = path
                        image.write(screenshot)
                    observation.screenshot_file = filename.as_posix()
                except OSError:
                    if saved_file is not None:
                        saved_file.unlink(missing_ok=True)
                        saved_file = None
                    observation.capture_error = "capture_write_error"

            values = {**asdict(observation), "links": json.dumps(observation.links, ensure_ascii=False)}
            with open_database(database) as db, db:
                save_site(db, site)
                db.execute("""
                    INSERT INTO observations (
                        id, site_id, observed_at_utc, requested_url, final_url, status_code, visible_text,
                        links, screenshot_file, navigation_error, extraction_error, capture_error
                    ) VALUES (
                        :id, :site_id, :observed_at_utc, :requested_url, :final_url, :status_code, :visible_text,
                        :links, :screenshot_file, :navigation_error, :extraction_error, :capture_error
                    )
                """, values)
        except BaseException:
            if saved_file is not None:
                saved_file.unlink(missing_ok=True)
            raise
    return observation


def main() -> int:
    parser = argparse.ArgumentParser(description="Guarda una observación del laboratorio con Chromium.")
    parser.add_argument("site_id")
    parser.add_argument("--config", type=Path, default=Path("sitios.laboratorio.example.json"))
    parser.add_argument("--db", type=Path, default=Path("data/monitor.sqlite3"))
    args = parser.parse_args()

    try:
        sites = load_sites(args.config)
        if args.site_id not in sites:
            parser.error("El identificador no figura en la configuración de sitios.")
        observation = observe_site(args.db, sites[args.site_id])
    except ProcessLockBusy:
        parser.error("Ya se está tomando una observación para esta base.")
    except ValueError as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error):
        parser.exit(2, "No se pudo guardar la observación. Revisa la ruta y los permisos.\n")

    print(json.dumps(asdict(observation), indent=2))
    return int(any((observation.navigation_error, observation.extraction_error, observation.capture_error)))


if __name__ == "__main__":
    raise SystemExit(main())
