#Requires -Version 5.1
# Reinicia SOLO los datos de demo de la empresa 01 en el período 202611.
# Pide confirmación escrita y usa demo_reset.py --si con el rol dueño.

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$Raiz = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Raiz "backend"
$Python = Join-Path $Backend ".venv\Scripts\python.exe"
$ScriptReset = Join-Path $Backend "scripts\demo_reset.py"

function Pausar {
    Read-Host "Pulsa Enter para cerrar esta ventana" | Out-Null
}

function Fallo([string]$mensaje) {
    Write-Host ""
    Write-Host "ERROR: $mensaje" -ForegroundColor Red
    Pausar
    exit 1
}

Write-Host "============================================"
Write-Host " Tax con Fe - Reiniciar datos de demo"
Write-Host "============================================"
Write-Host ""
Write-Host "Esto borrará cargas, comprobantes, alertas y cruces"
Write-Host "de la empresa 01 (Empresa de Prueba 01) en el período 202611."
Write-Host "No toca otras empresas, ni el padrón, ni la bitácora."
Write-Host ""

$confirmacion = Read-Host "Escribe REINICIAR para continuar"
if ($confirmacion -ne "REINICIAR") {
    Write-Host ""
    Write-Host "Cancelado: no se borró ningún dato." -ForegroundColor Yellow
    Pausar
    exit 0
}

if (-not (Test-Path $Python)) {
    Fallo "No se encontró el entorno virtual del backend: $Python"
}
if (-not (Test-Path $ScriptReset)) {
    Fallo "No se encontró backend\scripts\demo_reset.py."
}

Write-Host ""
Write-Host "Comprobando que la base de datos esté encendida..."
Push-Location $Raiz
$anterior = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & docker compose exec -T db pg_isready -U chullpi -d chullpi *> $null
    $baseLista = ($LASTEXITCODE -eq 0)
} catch {
    $baseLista = $false
} finally {
    $ErrorActionPreference = $anterior
    Pop-Location
}

if (-not $baseLista) {
    Write-Host ""
    Write-Host "La base de datos no está encendida." -ForegroundColor Yellow
    Write-Host "Ejecuta primero DEMO_INICIAR.bat y vuelve a intentar." -ForegroundColor Yellow
    Pausar
    exit 1
}
Write-Host "  Base de datos lista."

Write-Host ""
Write-Host "Borrando datos de demo..."
Push-Location $Backend
$anterior = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $Python $ScriptReset --si
    $codigo = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $anterior
    Pop-Location
}

if ($codigo -ne 0) {
    Fallo "demo_reset.py falló (código $codigo). Revisa el mensaje anterior."
}

Write-Host ""
Write-Host "============================================"
Write-Host " DATOS DE DEMO REINICIADOS"
Write-Host "============================================"
Write-Host "La empresa 01 quedó vacía en el período 202611."
Write-Host "En el panel de la empresa verás 'Pendiente de subir'."
Write-Host "Vuelve a cargar los archivos de muestras\cruce\ cuando quieras repetir la demo."
Write-Host ""
Pausar
exit 0
