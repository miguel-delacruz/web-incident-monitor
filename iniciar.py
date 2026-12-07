import argparse
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import webbrowser
from contextlib import ExitStack
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PANEL_PORT = 8010
LAB_PORT = 8011
DEPENDENCIES = ("requirements.txt", "requirements-browser.txt")


def install_requirements(environment: dict[str, str]) -> None:
    digest = hashlib.sha256()
    for filename in DEPENDENCIES:
        digest.update((ROOT / filename).read_bytes())
    stamp = Path(sys.prefix) / "configuracion-entrega.txt"
    version = digest.hexdigest()
    browser = DATA / "playwright"
    if stamp.is_file() and stamp.read_text(encoding="ascii") == version and any(browser.glob("chromium_headless_shell-*")):
        return

    print("Preparando las dependencias y Chromium. La primera vez necesita Internet.", flush=True)
    requirements = [item for filename in DEPENDENCIES for item in ("-r", filename)]
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install", *requirements],
                   cwd=ROOT, env=environment, check=True)
    subprocess.run([sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"],
                   cwd=ROOT, env=environment, check=True)
    stamp.write_text(version, encoding="ascii")


def require_free(port: int) -> None:
    with socket.socket() as check:
        try:
            check.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"El puerto local {port} está ocupado. Cierra el arranque anterior del proyecto.") from error


def wait_for_service(port: int, process: subprocess.Popen, expected: dict[str, str]) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                health = json.load(response)
            if all(health.get(key) == value for key, value in expected.items()):
                return
        except (URLError, ValueError, TimeoutError):
            pass
        time.sleep(.2)
    raise RuntimeError(f"El servicio del puerto {port} no inició correctamente.")


def start_process(stack: ExitStack, arguments: list[str], environment: dict[str, str]) -> subprocess.Popen:
    process = subprocess.Popen([sys.executable, *arguments], cwd=ROOT, env=environment)

    def stop_service() -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            # El ejecutable de .venv puede iniciar un Python hijo en Windows.
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            process.terminate()
        process.wait(timeout=5)

    stack.callback(stop_service)
    return process


def start_service(stack: ExitStack, target: str, port: int, expected: dict[str, str],
                  environment: dict[str, str]) -> subprocess.Popen:
    process = start_process(stack, ["-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port)], environment)
    wait_for_service(port, process, expected)
    return process


def start_worker(stack: ExitStack, environment: dict[str, str]) -> subprocess.Popen:
    from persistencia import open_database

    sites = json.loads((ROOT / "sitios.laboratorio.example.json").read_text(encoding="utf-8"))
    lab_url = f"http://127.0.0.1:{LAB_PORT}/"
    sites[0]["url"] = lab_url
    config = DATA / "sitios-demostracion.json"
    config.write_text(json.dumps(sites, ensure_ascii=False), encoding="utf-8")
    database = Path(environment["MONITOR_DATABASE"])
    with open_database(database) as connection:
        previous = connection.execute("SELECT coalesce(max(id), 0) FROM checks").fetchone()[0]
    process = start_process(stack, ["monitor_periodico.py", "--db", str(database), "--config", str(config),
                                    "--capturas", "--intervalo-laboratorio"], environment)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and process.poll() is None:
        with open_database(database) as connection:
            if connection.execute("SELECT 1 FROM checks WHERE id > ? AND site_id = 'laboratorio'", (previous,)).fetchone():
                return process
        time.sleep(.2)
    raise RuntimeError("El worker del laboratorio no registró su primera comprobación HTTP.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Inicia el panel y el laboratorio en Windows.")
    parser.add_argument("--verificar", action="store_true", help="Prueba los servicios y termina sin abrir el navegador.")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 13) or sys.prefix == sys.base_prefix:
        print("Ejecuta iniciar.cmd para usar el entorno virtual de Python 3.13.", file=sys.stderr)
        return 1

    environment = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(DATA / "playwright"),
                   "MONITOR_LAB_PORT": str(LAB_PORT), "MONITOR_DATABASE": str(DATA / "monitor.sqlite3")}
    try:
        require_free(PANEL_PORT)
        require_free(LAB_PORT)
        DATA.mkdir(exist_ok=True)
        install_requirements(environment)
        with ExitStack() as stack:
            lab = start_service(stack, "laboratorio:app", LAB_PORT, {"service": "laboratorio"}, environment)
            panel = start_service(stack, "main:app", PANEL_PORT, {"status": "ok"}, environment)
            worker = start_worker(stack, environment)
            url = f"http://127.0.0.1:{PANEL_PORT}/"
            print(f"Panel disponible en {url}", flush=True)
            if args.verificar:
                return 0
            webbrowser.open(url)
            while all(process.poll() is None for process in (lab, panel, worker)):
                time.sleep(1)
            raise RuntimeError("Uno de los servicios locales se detuvo.")
    except KeyboardInterrupt:
        return 0
    except subprocess.CalledProcessError:
        print("No se pudieron instalar las dependencias. Revisa la conexión a Internet y vuelve a ejecutar iniciar.cmd.", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
