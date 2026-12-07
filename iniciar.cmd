@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto iniciar
echo Preparando el entorno del proyecto...
if exist ".local-python\tools\python.exe" (
    ".local-python\tools\python.exe" -m venv .venv
) else (
    py -3.13 -m venv .venv
)
if errorlevel 1 goto error

:iniciar
".venv\Scripts\python.exe" iniciar.py %*
if errorlevel 1 goto error
exit /b 0

:error
echo No se pudo iniciar el panel. Revisa el mensaje anterior.
if /i not "%~1"=="--verificar" pause
exit /b 1
