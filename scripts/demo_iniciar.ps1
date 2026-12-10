#Requires -Version 5.1
param(
    [switch]$Publico
)
# Arranca toda la demo de Tax con Fe con un solo doble clic.
# Con -Publico no abre el login local y levanta un túnel ngrok hacia la API.
# Los procesos quedan ocultos; sus logs y PIDs viven en logs/ (ignorada por git).

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$Raiz = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Raiz "backend"
$Frontend = Join-Path $Raiz "frontend"
$Logs = Join-Path $Raiz "logs"
$PidFile = Join-Path $Logs "demo_pids.json"
$Python = Join-Path $Backend ".venv\Scripts\python.exe"
$Arq = Join-Path $Backend ".venv\Scripts\arq.exe"
$EmpresaDemo = "00000000-0000-4000-8000-000000000001"
$script:Procesos = @()

if ($Publico) {
    # Fuerza que el seed exija SEED_PASSWORD antes de exponer la API.
    $env:ENV = "production"
} else {
    $env:ENV = "development"
}

New-Item -ItemType Directory -Force -Path $Logs | Out-Null

function Fallo([string]$mensaje) {
    $rutaError = Join-Path $Logs "demo_error.log"
    $linea = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $mensaje
    Add-Content -Path $rutaError -Value $linea -Encoding UTF8
    Write-Host ""
    Write-Host "ERROR: $mensaje" -ForegroundColor Red
    Write-Host "Detalle: $rutaError" -ForegroundColor Yellow
    Read-Host "Pulsa Enter para cerrar esta ventana"
    exit 1
}

function Guardar-Pids {
    $datos = @()
    foreach ($item in $script:Procesos) {
        $proceso = $item.Proceso
        $inicio = ""
        try {
            if (-not $proceso.HasExited) {
                $inicio = [string]$proceso.StartTime.ToUniversalTime().Ticks
            }
        } catch {
            $inicio = ""
        }
        $datos += [pscustomobject]@{
            nombre = $item.Nombre
            pid    = $proceso.Id
            inicio = $inicio
        }
    }
    if ($datos.Count -gt 0) {
        ConvertTo-Json -InputObject $datos -Depth 4 |
            Set-Content -Path $PidFile -Encoding UTF8
    }
}

function Detener-Registros($registros) {
    foreach ($registro in @($registros)) {
        if ($null -eq $registro -or $null -eq $registro.pid) { continue }
        $proceso = Get-Process -Id ([int]$registro.pid) -ErrorAction SilentlyContinue
        if ($null -eq $proceso) { continue }
        $inicioActual = ""
        try {
            $inicioActual = [string]$proceso.StartTime.ToUniversalTime().Ticks
        } catch {
            continue
        }
        if ($registro.inicio -and $inicioActual -ne [string]$registro.inicio) {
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

function Nombre-Propietario([int]$puerto) {
    $conexion = Get-NetTCPConnection -LocalPort $puerto -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($null -eq $conexion) { return "otro programa" }
    $proceso = Get-Process -Id $conexion.OwningProcess -ErrorAction SilentlyContinue
    if ($null -eq $proceso) { return "otro programa" }
    return "$($proceso.ProcessName) (PID $($proceso.Id))"
}

function Docker-Responde {
    $anterior = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & docker info *> $null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $anterior
    }
}

function Ejecutar-Comando(
    [string]$descripcion,
    [string]$archivo,
    [string[]]$argumentos,
    [string]$directorio,
    [string]$log
) {
    Write-Host $descripcion
    Push-Location $directorio
    $anterior = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $salida = (& $archivo @argumentos 2>&1 | Out-String)
        $codigo = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $anterior
        Pop-Location
    }
    if ($salida -and $salida.Trim().Length -gt 0) {
        Add-Content -Path (Join-Path $Logs $log) -Value $salida -Encoding UTF8
    }
    if ($codigo -ne 0) {
        Fallo "$descripcion falló (código $codigo). Revisa logs\$log."
    }
    Write-Host "  Completado."
}

function Iniciar-Oculto(
    [string]$nombre,
    [string]$archivo,
    [string[]]$argumentos,
    [string]$directorio,
    [string]$logBase
) {
    $salida = Join-Path $Logs "$logBase.out.log"
    $errorLog = Join-Path $Logs "$logBase.err.log"
    Remove-Item -Path $salida, $errorLog -Force -ErrorAction SilentlyContinue
    try {
        $proceso = Start-Process -FilePath $archivo -ArgumentList $argumentos `
            -WorkingDirectory $directorio -WindowStyle Hidden `
            -RedirectStandardOutput $salida -RedirectStandardError $errorLog -PassThru
    } catch {
        Fallo "No se pudo iniciar $nombre. Revisa logs\$logBase.err.log. Detalle: $($_.Exception.Message)"
    }
    Start-Sleep -Milliseconds 700
    if ($proceso.HasExited) {
        Fallo "El proceso $nombre se cerró al iniciar. Revisa logs\$logBase.err.log."
    }
    $script:Procesos += [pscustomobject]@{ Nombre = $nombre; Proceso = $proceso }
    Guardar-Pids
    Write-Host "  $nombre iniciado (PID $($proceso.Id))."
}

function Esperar-Url([string]$url, [int]$segundos, [string]$nombre) {
    Write-Host "Esperando a que $nombre responda..."
    $limite = (Get-Date).AddSeconds($segundos)
    while ((Get-Date) -lt $limite) {
        try {
            $respuesta = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($respuesta.StatusCode -ge 200 -and $respuesta.StatusCode -lt 500) {
                Write-Host "  Listo: $nombre ya responde."
                return
            }
        } catch {
            # Todavía no responde; se reintenta.
        }
        Start-Sleep -Seconds 2
    }
    Fallo "$nombre no respondió en $segundos segundos. Revisa los archivos de logs\."
}

function Leer-VariableEntorno([string]$nombre) {
    # Lee una variable del proceso o del .env; no imprime su valor.
    $valor = [Environment]::GetEnvironmentVariable($nombre, "Process")
    if ($valor) { return $valor.Trim() }
    $rutaEnv = Join-Path $Raiz ".env"
    if (Test-Path $rutaEnv) {
        foreach ($linea in Get-Content -Path $rutaEnv -Encoding UTF8) {
            if ($linea -match "^\s*$([regex]::Escape($nombre))\s*=\s*(.*)$") {
                $valor = $matches[1].Trim().Trim('"').Trim("'")
                if ($valor) { return $valor }
            }
        }
    }
    return ""
}

function Esperar-Ngrok([int]$segundos) {
    Write-Host "Esperando la URL pública de ngrok..."
    $limite = (Get-Date).AddSeconds($segundos)
    while ((Get-Date) -lt $limite) {
        try {
            $respuesta = Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 3
            $tunel = @($respuesta.tunnels) |
                Where-Object { $_.public_url -like "https://*" } |
                Select-Object -First 1
            if ($null -ne $tunel) {
                Write-Host "  Túnel listo: $($tunel.public_url)"
                return [string]$tunel.public_url
            }
        } catch {
            # La interfaz local de ngrok todavía no responde.
        }
        Start-Sleep -Seconds 2
    }
    return ""
}

Write-Host "============================================"
Write-Host " Tax con Fe - Iniciando la demo"
Write-Host "============================================"

# 1. Verificaciones previas y limpieza de una ejecución anterior propia.
if (-not (Test-Path $Python)) {
    Fallo "No se encontró el entorno virtual del backend: $Python"
}
if (-not (Test-Path $Arq)) {
    Fallo "No se encontró el worker ARQ en $Arq"
}
$npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($null -eq $npmCmd) {
    Fallo "No se encontró npm.cmd. Instala Node.js y vuelve a intentar."
}
$Npm = $npmCmd.Source

$Ngrok = $null
if ($Publico) {
    $ngrokCmd = Get-Command ngrok -ErrorAction SilentlyContinue
    if ($null -eq $ngrokCmd) {
        Fallo "No se encontró ngrok. Instálalo y configura tu authtoken con 'ngrok config add-authtoken ...' (el token no se guarda en este repo)."
    }
    $Ngrok = $ngrokCmd.Source
    if (-not (Leer-VariableEntorno "SEED_PASSWORD")) {
        Fallo "En modo público debes definir SEED_PASSWORD en .env o en el entorno antes de iniciar."
    }
}

if (Test-Path $PidFile) {
    Write-Host "Detectada una ejecución anterior. Deteniendo sus procesos..."
    try {
        $previos = Get-Content -Path $PidFile -Raw | ConvertFrom-Json
        Detener-Registros $previos
    } catch {
        Write-Host "  No se pudo leer la lista anterior; se continúa."
    }
    Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}

$puertosDemo = @(8000, 3000)
if ($Publico) { $puertosDemo += 4040 }
foreach ($puerto in $puertosDemo) {
    if (Puerto-Ocupado $puerto) {
        Fallo "El puerto $puerto está ocupado por $(Nombre-Propietario $puerto). Cierra ese programa y vuelve a intentar."
    }
}

# 2. Docker Desktop y contenedores.
if ($null -eq (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fallo "No se encontró Docker. Instala Docker Desktop y vuelve a intentar."
}

if (-not (Docker-Responde)) {
    Write-Host "Docker Desktop no está iniciado. Iniciando Docker Desktop..."
    $candidatos = @(
        (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Docker\Docker\Docker Desktop.exe")
    )
    $dockerExe = $candidatos | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if ($null -eq $dockerExe) {
        Fallo "No se encontró Docker Desktop en las rutas habituales. Ábrelo manualmente y vuelve a intentar."
    }
    Start-Process -FilePath $dockerExe | Out-Null
    $limiteDocker = (Get-Date).AddMinutes(3)
    while ((Get-Date) -lt $limiteDocker) {
        if (Docker-Responde) { break }
        Write-Host "." -NoNewline
        Start-Sleep -Seconds 5
    }
    Write-Host ""
    if (-not (Docker-Responde)) {
        Fallo "Docker Desktop no respondió en 3 minutos. Ábrelo manualmente, espera a que esté listo y vuelve a intentar."
    }
}
Write-Host "Docker Desktop está listo."

Write-Host "Levantando PostgreSQL y Redis..."
Push-Location $Raiz
$anteriorDocker = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $salidaDocker = (& docker compose up -d db redis 2>&1 | Out-String)
    $codigoDocker = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $anteriorDocker
    Pop-Location
}
if ($salidaDocker -and $salidaDocker.Trim().Length -gt 0) {
    Add-Content -Path (Join-Path $Logs "docker.log") -Value $salidaDocker -Encoding UTF8
}
if ($codigoDocker -ne 0) {
    Fallo "No se pudieron levantar los contenedores. Revisa logs\docker.log."
}
Write-Host "  PostgreSQL y Redis están arriba."

Write-Host "Esperando a que PostgreSQL acepte conexiones..."
$limitePostgres = (Get-Date).AddSeconds(120)
$postgresListo = $false
$anteriorPg = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    while ((Get-Date) -lt $limitePostgres) {
        Push-Location $Raiz
        try {
            & docker compose exec -T db pg_isready -U chullpi -d chullpi *> $null
            if ($LASTEXITCODE -eq 0) { $postgresListo = $true; break }
        } finally {
            Pop-Location
        }
        Start-Sleep -Seconds 2
    }
} finally {
    $ErrorActionPreference = $anteriorPg
}
if (-not $postgresListo) {
    Fallo "PostgreSQL no aceptó conexiones en 2 minutos. Revisa logs\docker.log."
}
Write-Host "  PostgreSQL listo."

# 3. Migraciones y preparación de datos de demo.
Ejecutar-Comando "Aplicando migraciones (alembic upgrade head)..." `
    $Python @("-m", "alembic", "upgrade", "head") $Backend "preparacion.log"
Ejecutar-Comando "Preparando datos y archivos de demo..." `
    $Python @("scripts\demo_preparar.py") $Backend "preparacion.log"

$rce = Join-Path $Raiz "muestras\cruce\compras_rce.txt"
$contanet = Join-Path $Raiz "muestras\cruce\compras_contanet.xlsx"
if (-not (Test-Path $rce) -or -not (Test-Path $contanet)) {
    Fallo "No se generaron los archivos de demo. Revisa logs\preparacion.log."
}

# 4. API, worker y frontend ocultos.
Write-Host "Iniciando API, worker y frontend..."
Iniciar-Oculto "API" $Python `
    @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") `
    $Backend "api"
Iniciar-Oculto "worker ARQ" $Arq `
    @("app.workers.settings.WorkerSettings") `
    $Backend "worker"

Iniciar-Oculto "frontend" $Npm `
    @("run", "dev") `
    $Frontend "frontend"

Esperar-Url "http://localhost:8000/health" 120 "la API"
Esperar-Url "http://localhost:3000/login" 180 "el frontend"

# 5. En modo público, túnel ngrok hacia la API; nunca se abre el login local.
$UrlApiPublica = ""
if ($Publico) {
    $dominio = Leer-VariableEntorno "NGROK_DOMAIN"
    $argumentosNgrok = @("http", "8000")
    if ($dominio) {
        if ($dominio -notmatch "^https?://") { $dominio = "https://$dominio" }
        $argumentosNgrok += @("--url", $dominio)
        Write-Host "Dominio ngrok configurado: $dominio"
    } else {
        Write-Host "NGROK_DOMAIN vacío: se usará el dominio dev asignado a tu cuenta."
    }
    Write-Host "Iniciando túnel ngrok hacia el puerto 8000..."
    Iniciar-Oculto "ngrok" $Ngrok $argumentosNgrok $Raiz "ngrok"
    $UrlApiPublica = Esperar-Ngrok 45
    if (-not $UrlApiPublica) { $UrlApiPublica = $dominio }
    if (-not $UrlApiPublica) {
        Fallo "ngrok arrancó pero no se pudo leer la URL pública. Revisa logs\ngrok.err.log."
    }
} else {
    try {
        Start-Process "http://localhost:3000/login" | Out-Null
    } catch {
        Write-Host "No se pudo abrir el navegador automáticamente. Abre http://localhost:3000/login"
    }
}

Write-Host ""
Write-Host "============================================"
if ($Publico) {
    Write-Host " DEMO PÚBLICA LISTA"
} else {
    Write-Host " DEMO LISTA"
}
Write-Host "============================================"
Write-Host "Usuarios de prueba:"
Write-Host "  admin@example.test         (admin FF)"
Write-Host "  especialista@example.test  (especialista)"
Write-Host "  revisor@example.test       (revisor)"
Write-Host "  cliente@example.test       (cliente)"
Write-Host ""
Write-Host "Contraseña: la definida en SEED_PASSWORD (.env). No se muestra en pantalla."
Write-Host ""
Write-Host "Archivos de demo:"
Write-Host "  RCE (TXT):      $rce"
Write-Host "  Contanet (XLSX): $contanet"
Write-Host ""
Write-Host "Empresa de demo: $EmpresaDemo (Empresa de Prueba 01)"
if ($Publico) {
    Write-Host "API pública (ngrok): $UrlApiPublica"
    Write-Host "Configura NEXT_PUBLIC_API_URL=$UrlApiPublica en Vercel"
    Write-Host "y CORS_ORIGINS con la URL pública de tu frontend en Vercel."
    Write-Host "Abre tu frontend de Vercel; el login local no se abre."
} else {
    Write-Host "Escribe uno de estos usuarios y la contraseña en el login."
    Write-Host "Abre http://localhost:3000/login en el navegador."
}
Write-Host "Para reiniciar los datos, usa DEMO_REINICIAR_DATOS.bat."
Write-Host "Para cerrar todo, haz doble clic en DEMO_CERRAR.bat."
Write-Host ""
Write-Host "Esta ventana se puede cerrar; la demo sigue funcionando."
exit 0
