#Requires -Version 5.1
# Detiene los procesos guardados por demo_iniciar.ps1 y los contenedores db/redis.
# No cierra Docker Desktop ni borra datos.

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Raiz = Split-Path -Parent $PSScriptRoot
$Logs = Join-Path $Raiz "logs"
$PidFile = Join-Path $Logs "demo_pids.json"

New-Item -ItemType Directory -Force -Path $Logs | Out-Null

function Fallo([string]$mensaje) {
    Write-Host ""
    Write-Host "ERROR: $mensaje" -ForegroundColor Red
    Read-Host "Pulsa Enter para cerrar esta ventana"
    exit 1
}

function Detener-Registros($registros) {
    foreach ($registro in @($registros)) {
        if ($null -eq $registro -or $null -eq $registro.pid) { continue }
        $proceso = Get-Process -Id ([int]$registro.pid) -ErrorAction SilentlyContinue
        if ($null -eq $proceso) {
            Write-Host "  $($registro.nombre): ya estaba detenido."
            continue
        }
        $inicioActual = ""
        try {
            $inicioActual = [string]$proceso.StartTime.ToUniversalTime().Ticks
        } catch {
            continue
        }
        if ($registro.inicio -and $inicioActual -ne [string]$registro.inicio) {
            Write-Host "  $($registro.nombre): el PID fue reutilizado por otro programa; no se toca."
            continue
        }
        $anterior = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & taskkill.exe /PID ([int]$registro.pid) /T /F *> $null
        } finally {
            $ErrorActionPreference = $anterior
        }
        Write-Host "  Detenido: $($registro.nombre) (PID $($registro.pid))."
    }
}

function Puerto-Ocupado([int]$puerto) {
    $conexion = Get-NetTCPConnection -LocalPort $puerto -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    return ($null -ne $conexion)
}

Write-Host "============================================"
Write-Host " Tax con Fe - Cerrando la demo"
Write-Host "============================================"

if (Test-Path $PidFile) {
    Write-Host "Deteniendo API, worker y frontend..."
    try {
        $registros = Get-Content -Path $PidFile -Raw | ConvertFrom-Json
        Detener-Registros $registros
    } catch {
        Write-Host "  No se pudo leer la lista de procesos; se continúa con los contenedores."
    }
    Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "No hay procesos de una ejecución anterior guardados."
}

Write-Host "Deteniendo PostgreSQL y Redis..."
Push-Location $Raiz
$anterior = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $salida = (& docker compose stop db redis 2>&1 | Out-String)
    $codigo = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $anterior
    Pop-Location
}
if ($salida -and $salida.Trim().Length -gt 0) {
    Add-Content -Path (Join-Path $Logs "docker.log") -Value $salida -Encoding UTF8
}
if ($codigo -ne 0) {
    Fallo "No se pudieron detener los contenedores. Revisa logs\docker.log."
}
Write-Host "  Contenedores detenidos."

Start-Sleep -Seconds 1
Write-Host ""
Write-Host "Comprobación de puertos:"
foreach ($puerto in @(8000, 3000)) {
    if (Puerto-Ocupado $puerto) {
        Write-Host "  Puerto ${puerto}: todavía ocupado (puede tardar unos segundos)." -ForegroundColor Yellow
    } else {
        Write-Host "  Puerto ${puerto}: libre."
    }
}

Write-Host ""
Write-Host "Demo cerrada. Docker Desktop sigue abierto y los datos se conservan."
exit 0
