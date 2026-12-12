@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem Ingesta del corpus oficial a Neon desde PC local.
rem NO imprime ni guarda la cadena de conexion. Solo variables de entorno del proceso.

cd /d "%~dp0\.."

echo.
echo === Ingesta de corpus oficial a Neon ===
echo Se pedira la DATABASE_URL_OWNER (rol dueno) de Neon. No se mostrara en pantalla.
echo.

for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$s = Read-Host 'DATABASE_URL_OWNER (Neon, rol dueno)' -AsSecureString; $b=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($s); try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }"`) do set "DATABASE_URL_OWNER=%%P"

if "!DATABASE_URL_OWNER!"=="" (
  echo ERROR: no se recibio la URL.
  exit /b 1
)

set "ENV=production"
set "EMBED_PROVIDER=ollama"
set "EMBED_MODEL=nomic-embed-text"
set "LLM_PROVIDER=ollama"
set "PGSSLMODE=require"

echo.
echo [1/4] Comprobando Ollama local...
curl -fsS http://localhost:11434/api/tags >nul 2>&1
if errorlevel 1 (
  echo ERROR: Ollama no responde en http://localhost:11434. Inicia Ollama y vuelve a intentar.
  goto :cleanup_fail
)

curl -fsS http://localhost:11434/api/tags | findstr /I "nomic-embed-text" >nul 2>&1
if errorlevel 1 (
  echo ERROR: no se encontro el modelo nomic-embed-text en Ollama.
  echo Ejecuta: ollama pull nomic-embed-text
  goto :cleanup_fail
)
echo OK: Ollama responde y tiene nomic-embed-text.

echo.
echo [2/4] Comprobando conexion y estado de migraciones (alembic current)...
.venv\Scripts\python.exe scripts\_ingestar_neon_helper.py check
if errorlevel 1 (
  echo ERROR: fallo la comprobacion de conexion/migraciones.
  goto :cleanup_fail
)

echo.
echo Si la revision mostrada NO es la mas reciente (head), aplica migraciones manualmente antes de seguir.
set /p CONFIRMA=Continuar con la ingesta? (SI/no): 
if /I not "!CONFIRMA!"=="SI" (
  echo Cancelado. No se ingesto nada.
  goto :cleanup_ok
)

echo.
echo [3/4] Ejecutando ingesta oficial...
echo AVISO: el script pedira confirmacion "SI" para borrar/reingestar corpus oficial.
.venv\Scripts\python.exe scripts\_ingestar_neon_helper.py ingest
if errorlevel 1 (
  echo ERROR: la ingesta fallo.
  goto :cleanup_fail
)

echo.
echo [4/4] Conteos finales...
.venv\Scripts\python.exe scripts\_ingestar_neon_helper.py counts
if errorlevel 1 (
  echo ERROR: no se pudieron leer los conteos.
  goto :cleanup_fail
)

echo.
echo Listo.
goto :cleanup_ok

:cleanup_fail
set "DATABASE_URL_OWNER="
endlocal
exit /b 1

:cleanup_ok
set "DATABASE_URL_OWNER="
endlocal
exit /b 0
