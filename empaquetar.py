import argparse
import re
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from zipfile import ZIP_DEFLATED, ZipFile

from adaptador_openrouter import read_router_config

ROOT = Path(__file__).resolve().parent
FILES = (
    ".env.example", ".gitignore", "README.md", "iniciar.cmd", "iniciar.py", "main.py", "panel.py", "laboratorio.py",
    "monitor.py", "monitor_periodico.py", "comprobar_http.py", "sitios.py", "persistencia.py", "incidentes.py",
    "observar.py", "referencias.py", "analizar.py", "adaptador_openrouter.py", "sitios.example.json",
    "sitios.laboratorio.example.json", "requirements.txt", "requirements-browser.txt", "requirements-dev.txt",
    ".dockerignore", ".github/workflows/ci.yml", "Dockerfile", "compose.yaml", "preparar_contexto.py",
    "sitios.compose.example.json", "pytest.ini",
)


def add_windows_python(archive: ZipFile, nuget: Path) -> None:
    with ZipFile(nuget) as python:
        names = set(python.namelist())
        if not {"tools/python.exe", "tools/python313.dll", "tools/LICENSE.txt"} <= names:
            raise ValueError("El paquete de Python no tiene los archivos esperados para Windows.")
        for entry in python.infolist():
            parts = PurePosixPath(entry.filename).parts
            if not entry.is_dir() and parts[:1] == ("tools",) and ".." not in parts:
                destination = PurePosixPath(".local-python", *parts)
                with python.open(entry) as source, archive.open(destination.as_posix(), "w") as target:
                    copyfileobj(source, target)


def main() -> int:
    parser = argparse.ArgumentParser(description="Crea el ZIP de Windows para distribución privada.")
    parser.add_argument("--salida", type=Path, default=ROOT / "data/entrega/Web-Incident-Monitor-privado.zip")
    args = parser.parse_args()
    destination = args.salida.resolve()
    local_data = (ROOT / "data").resolve()
    if not destination.is_relative_to(local_data) or destination.suffix.lower() != ".zip":
        parser.error("Guarda el ZIP privado dentro de data/, la carpeta ignorada por Git.")

    config = read_router_config(ROOT / ".env", use_environment=False)
    if config is None:
        parser.error("Configura el .env local antes de crear el ZIP privado.")
    if not all(re.fullmatch(r"[A-Za-z0-9_./:@-]+", value) for value in (config.api_key, config.model, config.provider)):
        parser.error("Revisa el formato de la configuración de OpenRouter.")

    runtime = sorted((ROOT / ".local-python").glob("python.3.13.*.zip"))
    if not runtime:
        parser.error("Falta el paquete oficial de Python 3.13 para incluir el intérprete de Windows.")
    paths = [ROOT / filename for filename in FILES]
    for folder, pattern in (("recursos_panel", "*"), ("plantillas_panel", "*.html"), ("tests", "test_*.py")):
        paths.extend(sorted(path for path in (ROOT / folder).glob(pattern) if path.is_file()))
    local_env = (f"OPENROUTER_LIVE_ENABLED=1\nOPENROUTER_API_KEY={config.api_key}\n"
                 f"OPENROUTER_MODEL={config.model}\nOPENROUTER_PROVIDER={config.provider}\n")

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with ZipFile(destination, "x", compression=ZIP_DEFLATED) as archive:
            for path in paths:
                archive.write(path, path.relative_to(ROOT).as_posix())
            add_windows_python(archive, runtime[-1])
            archive.writestr(".env", local_env)
    except FileExistsError:
        parser.error("El ZIP ya existe. Indica otro nombre en --salida.")
    print(f"ZIP privado creado: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
