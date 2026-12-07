from pathlib import Path
from shutil import copy2
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parent


def main() -> None:
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    destination = Path(mkdtemp(prefix="contexto-docker-", dir=data))
    patterns = ("Dockerfile", ".dockerignore", "pytest.ini", "*.py", "requirements*.txt", "sitios*.example.json",
                "plantillas_panel/*.html", "recursos_panel/*", "tests/test_*.py")
    for pattern in patterns:
        for source in ROOT.glob(pattern):
            if source.is_file():
                target = destination / source.relative_to(ROOT)
                target.parent.mkdir(exist_ok=True)
                copy2(source, target)
    print(destination)


if __name__ == "__main__":
    main()
