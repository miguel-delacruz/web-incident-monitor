import argparse
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import isfinite
from time import perf_counter

import httpx2

DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_REDIRECTS = 5


class RedirectOutsideOrigin(httpx2.RequestError):
    pass


@dataclass(frozen=True)
class CheckResult:
    checked_at_utc: str
    duration_ms: float
    status_code: int | None
    error: str | None


def check_url(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    transport: httpx2.BaseTransport | None = None,
    restrict_redirect_origin: bool = False,
) -> CheckResult:
    if not isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("El timeout debe ser un número finito mayor que cero.")

    status_code = None
    error = None
    with httpx2.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        transport=transport,
    ) as client:
        checked_at_utc = datetime.now(UTC).isoformat(timespec="milliseconds")
        started = perf_counter()
        try:
            target = httpx2.URL(url)
            if target.scheme not in ("http", "https") or not target.host:
                raise httpx2.InvalidURL("Se requiere una URL HTTP o HTTPS absoluta.")

            if restrict_redirect_origin:
                # El hook se ejecuta también antes de enviar cada redirección.
                origin = (target.scheme, target.host, target.port)

                def check_origin(request: httpx2.Request) -> None:
                    url = request.url
                    if (url.scheme, url.host, url.port) != origin:
                        raise RedirectOutsideOrigin("Destino fuera del origen configurado.")

                client.event_hooks["request"].append(check_origin)

            with client.stream("GET", target) as response:
                status_code = response.status_code
                if not response.is_success:
                    error = "http_status"
        except (httpx2.InvalidURL, httpx2.UnsupportedProtocol):
            error = "invalid_url"
        except httpx2.TooManyRedirects:
            error = "too_many_redirects"
        except RedirectOutsideOrigin:
            error = "redirect_outside_origin"
        except httpx2.TimeoutException:
            error = "timeout"
        except httpx2.ConnectError:
            error = "connection_error"
        except httpx2.RequestError:
            error = "network_error"
        duration_ms = round((perf_counter() - started) * 1000, 2)

    return CheckResult(
        checked_at_utc=checked_at_utc,
        duration_ms=duration_ms,
        status_code=status_code,
        error=error,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Comprueba una URL por HTTP o HTTPS.")
    parser.add_argument("url", help="URL completa del sitio que quieres consultar.")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Tiempo de espera en segundos (por defecto, %(default)s).",
    )
    args = parser.parse_args()

    try:
        result = check_url(args.url, timeout_seconds=args.timeout)
    except ValueError as error:
        parser.error(str(error))

    ok = result.error is None
    print(json.dumps({"ok": ok, **asdict(result)}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
