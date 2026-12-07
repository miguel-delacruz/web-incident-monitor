FROM python:3.13-slim-bookworm AS aplicacion

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY requirements.txt requirements-browser.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && python -m pip install --no-cache-dir -r requirements.txt -r requirements-browser.txt \
    && python -m playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 monitor \
    && mkdir /app/data \
    && chown monitor:monitor /app/data

COPY *.py sitios*.example.json ./
COPY plantillas_panel/ plantillas_panel/
COPY recursos_panel/ recursos_panel/

FROM aplicacion AS pruebas
COPY requirements-dev.txt pytest.ini ./
RUN python -m pip install --no-cache-dir -r requirements-dev.txt
COPY tests/ tests/
USER monitor
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]

FROM aplicacion AS runtime
USER monitor
EXPOSE 8010
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8010"]
