# web-incident-monitor
Prototipo académico de monitoreo web para el caso de Vía Comunicativa. La versión actual comprueba disponibilidad HTTP y guarda el historial por sitio. La revisión de cambios de contenido forma parte del alcance del proyecto.

## Inicio local en PowerShell

La aplicación inicial ofrece `GET /health` para comprobar que el proceso web responde. Se ejecuta en Windows con Python 3.13.

Desde la raíz del repositorio, crea un entorno virtual para aislar las dependencias del proyecto.

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Si el intérprete del proyecto está en `.local-python` y `python` no está en el `PATH`, usa `.\.local-python\tools\python.exe` en los dos primeros comandos. Si tu terminal permite ejecutar `Activate.ps1`, puedes activar el entorno con `.\.venv\Scripts\Activate.ps1` y usar `python` en los comandos posteriores.

Ejecuta la prueba local y luego inicia Uvicorn, el servidor HTTP de la aplicación.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_health.py
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

La prueba debe mostrar `1 passed`. Con Uvicorn activo, consulta la ruta desde otra terminal de PowerShell.

```powershell
curl.exe -i http://127.0.0.1:8000/health
```

La respuesta esperada es HTTP `200 OK` con `{"status":"ok"}`. `Ctrl+C` detiene Uvicorn. La prueba automatizada consulta la aplicación en memoria y puede ejecutarse sin Internet una vez instaladas las dependencias.

La versión actual funciona sin crear `.env` ni configurar credenciales.

## Comprobar una URL desde PowerShell

Desde la raíz del repositorio, ejecuta una comprobación puntual. Puedes usar el mismo entorno virtual y ejecutar el comando con Uvicorn apagado.

```powershell
.\.venv\Scripts\python.exe check_http.py https://migueldelacruz.com --timeout 5
```

El resultado JSON indica si la comprobación salió bien (`ok`), cuándo empezó (`checked_at_utc`), cuánto tardó (`duration_ms`), el código HTTP final (`status_code`) y el tipo de fallo (`error`). La medición llega hasta las cabeceras de la respuesta final e incluye las redirecciones. Se siguen hasta cinco redirecciones y cualquier código final `2xx` cuenta como éxito.

Un `503` se registra como `http_status` con su código. Si vence el tiempo de espera, `error` es `timeout` y `status_code` es `null` porque falta una respuesta final. El timeout predeterminado es de cinco segundos por operación de red, como conectar o esperar datos. La duración total puede ser mayor si hay redirecciones u otras operaciones consecutivas.

Ejecuta todas las pruebas con el siguiente comando. Las comprobaciones HTTP de la suite usan respuestas y fallos simulados. La opción `-p no:cacheprovider` evita escribir `.pytest_cache`, útil si PowerShell muestra un aviso de acceso denegado a esa carpeta.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

## Guardar y consultar el historial en PowerShell

La lista local admite de uno a tres objetivos. Cada perfil incluye un identificador estable (`id`), nombre, URL, actividad, idioma esperado (`es` para español) y elementos de identidad. Desde la raíz del repositorio, crea la configuración de ejemplo si aún no tienes una.

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
if (-not (Test-Path -LiteralPath data/sitios.json)) {
    Copy-Item -LiteralPath sitios.example.json -Destination data/sitios.json
}
```

Inicia Uvicorn con el comando de arriba. En otra terminal comprueba el objetivo `local` del ejemplo y después consulta su registro.

```powershell
.\.venv\Scripts\python.exe monitor.py check local
.\.venv\Scripts\python.exe monitor.py history local --limit 1
```

La primera orden devuelve `ok: true` y `status_code: 200` con Uvicorn activo. `history` lee el registro de `data/monitor.sqlite3` y funciona después de apagar Uvicorn o cerrar la terminal. Si compruebas un sitio sin conexión disponible, también se guarda el fallo. Un objetivo sin observaciones devuelve `[]`.

`check` acepta identificadores configurados y sigue redirecciones dentro del mismo origen (esquema, host y puerto). Un cambio de origen produce `redirect_outside_origin`. Mantén el mismo `id` para conservar juntos los registros de un sitio. Al cambiar su URL, cada registro anterior conserva la URL consultada entonces.

## Estado y próximas tareas

Las etapas 0 y 1 están completas. El historial y los perfiles de la etapa 2 están verificados. Para conocer el flujo, ejecuta la comprobación de `local` de la sección anterior y confirma que `history` recupera el registro después de apagar Uvicorn.

El recorrido actual comienza en [`monitor.py`](monitor.py). Busca el perfil con [`sites.py`](sites.py), comprueba la URL con [`check_http.py`](check_http.py) y guarda el resultado con [`storage.py`](storage.py). [`main.py`](main.py) sirve `GET /health`.

### Siguiente incremento: disponibilidad e incidentes

1. Crear un worker único, ejecutado como proceso separado de FastAPI. Debe reutilizar la lista de sitios, la comprobación HTTP y el guardado en SQLite. El intervalo inicial es de 60 segundos para sitios reales y de 5 segundos solo para el laboratorio cuando esté disponible.
2. Abrir un incidente tras dos fallos consecutivos. Guardar la primera evidencia y el momento de confirmación. Si hay un incidente abierto, asociarle las comprobaciones fallidas siguientes. Cerrar tras dos éxitos consecutivos y reiniciar ese conteo si vuelve a fallar.
3. Probar apertura, recuperación interrumpida, ausencia de duplicados y reinicio con SQLite temporal y respuestas simuladas. Al reiniciar, conservar el estado y dejar el periodo sin ejecución sin observaciones.

Después siguen el laboratorio local y la captura con navegador, las referencias aprobadas y el análisis de contenido, el panel, Docker y la publicación de la imagen.

### Trabajo en equipo

Acuerden qué tarea tomará cada persona. Trabajen en ramas separadas y abran un pull request con el cambio, cómo probarlo y el resultado de las pruebas. Usen localhost o respuestas simuladas para provocar fallos. Compartan `sitios.example.json` como plantilla y mantengan `data/`, los archivos `.env` reales y las credenciales en sus equipos.
