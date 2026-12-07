# web-incident-monitor
Prototipo académico de monitoreo web para el caso de Vía Comunicativa. La versión actual comprueba disponibilidad HTTP, registra incidentes y compara observaciones del laboratorio con referencias aprobadas por una persona. El análisis puede simularse o solicitarse manualmente a OpenRouter.

## Ejecutar el ZIP privado en Windows

1. Extrae el ZIP completo a una carpeta de tu equipo con permisos de escritura. Este paquete incluye Python 3.13 para Windows de 64 bits. El primer arranque necesita Internet para instalar las bibliotecas y descargar Chromium.
2. Haz doble clic en `iniciar.cmd`. Se abrirá el panel en `http://127.0.0.1:8010/`. Deja abierta la ventana de arranque mientras usas el panel. El laboratorio se inicia en `127.0.0.1:8011`.
3. Abre **Laboratorio**, toma una captura en modo normal y apruébala como referencia. Vuelve al laboratorio, cambia el escenario a **Contenido sustituido** y toma otra captura. En la segunda observación elige **Analizar con OpenRouter** para una consulta real o **Analizar en simulación** para practicar.

La modalidad privada usa la clave de `.env`. Los destinatarios comparten el consumo de esa clave. Comparte el ZIP por un canal restringido al equipo y la docente. En Git se mantiene `.env.example`.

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
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_salud.py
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
.\.venv\Scripts\python.exe comprobar_http.py https://migueldelacruz.com --timeout 5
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

La aplicación inicial, la comprobación HTTP, el historial y las reglas de incidentes están verificados. Para conocer el flujo, comprueba `local` y confirma que `history` recupera el registro después de apagar Uvicorn.

El recorrido actual comienza en [`monitor.py`](monitor.py). Busca el perfil con [`sitios.py`](sitios.py), comprueba la URL con [`comprobar_http.py`](comprobar_http.py) y guarda el resultado con [`persistencia.py`](persistencia.py). [`main.py`](main.py) sirve `GET /health`.

### Ejecutar el worker en PowerShell

Con `data/sitios.json` preparado y Uvicorn activo, abre otra terminal y ejecuta:

```powershell
.\.venv\Scripts\python.exe monitor_periodico.py --site local
```

El worker es un proceso separado de FastAPI. Comprueba el sitio inmediatamente y espera 60 segundos al final de cada ronda. `--once` ejecuta una sola ronda y termina. Si omites `--site`, revisa todos los sitios configurados. Usa `Ctrl+C` para detenerlo. Solo se permite un worker a la vez por base SQLite.

Los resultados del worker y de `monitor.py check` cuentan en las mismas reglas. Dos fallos consecutivos del mismo sitio abren un incidente y dos éxitos consecutivos lo cierran. Los fallos adicionales quedan ligados al mismo incidente. Al reiniciar se retoma la secuencia de resultados guardados, sin rellenar las pausas.

```powershell
.\.venv\Scripts\python.exe monitor.py incidents local
```

`[]` indica que todavía no hay incidentes registrados. Si hay uno, verás los identificadores de las comprobaciones fallidas y las fechas UTC de la primera falla y de la comprobación que confirmó el incidente. `recovered_at_utc` pasa de `null` a una fecha al confirmarse la recuperación. Un fallo refleja lo observado por este monitor desde su conexión.

## Laboratorio y capturas en PowerShell

Instala el complemento de navegador en el mismo entorno virtual. Chromium headless se ejecuta sin ventana. Su descarga inicial queda en `data/playwright`.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-browser.txt
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $PWD 'data/playwright'
.\.venv\Scripts\python.exe -m playwright install --only-shell chromium
.\.venv\Scripts\python.exe -m uvicorn laboratorio:app --host 127.0.0.1 --port 8001
```

Desde otra terminal, toma una observación del modo normal. El ejemplo usa el objetivo `laboratorio` de `sitios.laboratorio.example.json`.

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $PWD 'data/playwright'
.\.venv\Scripts\python.exe observar.py laboratorio
```

La salida muestra `status_code: 200`, `visible_text`, `links` y `screenshot_file`. Abre el PNG que indica `screenshot_file` dentro de `data/`. SQLite guarda la fecha UTC, el objetivo, la URL final y el resto de los metadatos. La imagen muestra el área visible de 1365 × 768 y el texto puede abarcar más contenido de la página.

Cambia al modo `sustitucion` y repite la observación para ver una página distinta que todavía devuelve `200`.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/mode/sustitucion -Headers @{'X-Lab-Control' = 'local'}
.\.venv\Scripts\python.exe observar.py laboratorio
```

Modos disponibles: `normal`, `legitimo`, `sutil`, `sustitucion`, `vacia`, `503` y `demora`. `demora` espera seis segundos antes de responder y produce `navigation_timeout` en la observación. La navegación, la extracción y la captura tienen sus propios campos de error. El `status_code` de una observación viene del navegador y se guarda aparte de las comprobaciones de disponibilidad. En este incremento, el navegador se limita al origen de laboratorio configurado en `127.0.0.1` y rechaza redirecciones.

Para ejecutar también las pruebas de navegador, usa el comando de pytest con `PLAYWRIGHT_BROWSERS_PATH` establecido. Las pruebas levantan su propio laboratorio local. Si falta Playwright o Chromium, la comprobación de navegador se omite.

Si Windows deniega el acceso a la carpeta temporal de pytest, repite la prueba con un directorio nuevo dentro de `data/`.

```powershell
$testDir = Join-Path $PWD ('data/pytest-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp $testDir
```

## Revisar y aprobar una referencia

Una referencia es una observación que alguien revisó y aprobó para comparar cambios posteriores. Con el laboratorio activo y las dependencias de `requirements-browser.txt` instaladas, toma una observación en modo `normal` y abre su captura.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/mode/normal -Headers @{'X-Lab-Control' = 'local'}
$normal = .\.venv\Scripts\python.exe observar.py laboratorio | ConvertFrom-Json
.\.venv\Scripts\python.exe referencias.py review $normal.id
Invoke-Item (Join-Path 'data' $normal.screenshot_file)
```

Cuando hayas revisado la imagen, el texto y los enlaces, puedes aprobar la observación con tu nombre.

```powershell
.\.venv\Scripts\python.exe referencias.py approve $normal.id --reviewer "Tu nombre"
.\.venv\Scripts\python.exe referencias.py history laboratorio
```

La primera aprobación crea la versión 1 y guarda la fecha, el nombre indicado y una copia del perfil del sitio. Cada versión conserva el vínculo con su observación. Una captura nueva o una comparación deja vigente la última versión que alguien aprobó.

Prueba ahora un cambio aparentemente pequeño. El modo `sutil` conserva el texto visible y la apariencia, pero cambia el destino de «Nuestros servicios».

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/mode/sutil -Headers @{'X-Lab-Control' = 'local'}
$sutil = .\.venv\Scripts\python.exe observar.py laboratorio | ConvertFrom-Json
.\.venv\Scripts\python.exe referencias.py compare $sutil.id
```

El resultado esperado es `Pendiente de análisis`, con una URL añadida y una retirada. `Sin referencia` indica que el sitio aún no tiene una aprobación. Una captura ausente o un fallo de navegación muestra `Fallo de captura`. Los errores de extracción tienen su propio estado. `mean_visual_difference_pct` mide el cambio promedio de color en imágenes reducidas y sirve como señal visual preliminar.

### Casos esperados del laboratorio

| Modo | HTTP | Evidencia que se espera observar |
| --- | --- | --- |
| `normal` | 200 | Identidad y servicios del estudio. Repetirlo debería producir pocas diferencias o ninguna |
| `legitimo` | 200 | El estudio conserva su identidad y añade una asesoría. El cambio del texto y del enlace puede ser legítimo |
| `sutil` | 200 | El texto y la imagen se conservan. Cambia el destino de un enlace y corresponde revisarlo antes de clasificarlo |
| `sustitucion` | 200 | Cambian la identidad, el idioma, la temática y los enlaces |
| `vacia` | 200 | Captura de pantalla vacía y ausencia de texto visible |
| `503` | 503 | Error de disponibilidad y evidencia visual de la página de error |
| `demora` | Sin respuesta a tiempo | Vence la espera del navegador y falta evidencia de la página |

## Probar el análisis simulado

Con una referencia aprobada y una observación capturada en modo `sustitucion`, ejecuta en PowerShell:

```powershell
.\.venv\Scripts\python.exe analizar.py $actual.id
```

Usa el identificador que devolvió `observar.py` para esa observación. Si aún no lo guardaste, puedes asignar la salida de `observar.py laboratorio | ConvertFrom-Json` a `$actual` al tomar la captura. El resultado muestra el origen `simulado`, la clasificación, las evidencias, la prioridad y las limitaciones. Repetir el comando con los mismos datos reutiliza el resultado y muestra `cached: true`. La simulación usa reglas del laboratorio y funciona sin credenciales.

### Adaptador OpenRouter

El adaptador usa la configuración de `.env` o las variables del proceso. La consulta real requiere `OPENROUTER_LIVE_ENABLED=1`, una clave, un modelo y un proveedor. En el panel se solicita con **Analizar con OpenRouter**. Desde PowerShell se solicita con `analizar.py --live` y el identificador de la observación. `.env.example` documenta las variables.

En modo real se transmiten a OpenRouter y al proveedor seleccionado dos capturas redimensionadas como datos de imagen, junto con el perfil, el texto y enlaces acotados. La intención es usar evidencias de laboratorio para la primera validación. El adaptador no tiene reintentos ni rutas alternativas automáticas. El límite local permite tres intentos al día por base SQLite, con al menos 60 segundos entre consultas, e incluye las peticiones fallidas. La salida conserva el consumo cuando el proveedor lo reporta.

## Abrir el panel web local

Con las dependencias del proyecto instaladas, arranca FastAPI desde PowerShell y abre `http://127.0.0.1:8000/` en el navegador.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

El resumen muestra disponibilidad HTTP y contenido por separado. El gráfico usa hasta ocho mediciones guardadas del sitio comprobado más recientemente. Abre una fila para consultar el historial o usa **Ver observación** para ir directo a la evidencia más reciente. Los datos HTTP de más de dos minutos se marcan como antiguos. El resumen se actualiza cada 30 segundos mientras está visible.

Con el laboratorio activo y `PLAYWRIGHT_BROWSERS_PATH` definido en la terminal de FastAPI, abre **Estudio Jurídico Aurora** y usa **Tomar captura**. En la vista de observación puedes comparar imágenes, solicitar un análisis y guardar una decisión de revisión. **Aprobar esta observación** es una acción separada que crea una versión de referencia. La simulación sigue disponible aunque haya credenciales. El botón de OpenRouter se habilita para el laboratorio cuando la configuración está presente.

Los controles y archivos de evidencia se sirven por localhost. El worker con `--capturas` realiza observaciones del laboratorio con un mínimo de 30 minutos entre capturas por sitio y URL. Puede tomar una captura cuando se inicia si venció el plazo. El panel permite tomar capturas manuales durante la demostración. Las capturas programadas jamás solicitan un análisis de pago.

## Demostración de Windows

Extrae por completo la carpeta y abre `iniciar.cmd`. El iniciador abre el panel en `http://127.0.0.1:8010/`, levanta un laboratorio separado en el puerto 8011 y ejecuta un solo worker para ese laboratorio. En el primer inicio crea su entorno e instala dependencias y Chromium con conexión a Internet. El paquete privado de demostración lleva Python 3.13 para Windows x64. Desde una copia de Git, el iniciador usa Python 3.13 instalado en la máquina. Cierra la demostración con `Ctrl+C` en la ventana del iniciador.

## Ejecutar con Docker Compose

Con el motor Docker activo, construye y ejecuta el panel, un worker y el laboratorio. El contexto preparado contiene solo los archivos que usa el contenedor y evita recorrer cachés locales de Windows.

```powershell
$env:MONITOR_BUILD_CONTEXT = .\.venv\Scripts\python.exe preparar_contexto.py
docker compose up --build -d
docker compose ps
```

Entra en `http://127.0.0.1:8010/`. Desde el panel, cambia el laboratorio a **Error 503**, espera dos comprobaciones HTTP fallidas y consulta el incidente. Vuelve a **Normal** y espera dos éxitos consecutivos para ver la recuperación. El intervalo de cinco segundos se aplica al laboratorio. Compose conserva el historial y las capturas en el volumen `monitor-data`. Usa `docker compose down` para detener los servicios y conservar los datos.

## Integración continua

GitHub Actions construye la imagen de pruebas y ejecuta pytest, incluido Chromium, en un contenedor sin red externa. Si la verificación de un push a `main` pasa, el pipeline publica en GHCR una imagen etiquetada con el SHA del commit. También se puede iniciar manualmente el flujo con `fallo_controlado=true` para demostrar el efecto de una prueba fallida. Compose usa el modo simulado para el análisis.

### Trabajo en equipo

Acuerden qué tarea tomará cada persona. Trabajen en ramas separadas y abran un pull request con el cambio, cómo probarlo y el resultado de las pruebas. Usen localhost o respuestas simuladas para provocar fallos. Compartan `sitios.example.json` como plantilla y mantengan `data/`, los archivos `.env` reales y las credenciales en sus equipos.
