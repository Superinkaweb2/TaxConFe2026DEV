"""Despliegue de Tax con Fe en Modal (demo gratuita, mínimo costo).

- API (FastAPI) en CPU pequeña, sin Ollama.
- LLM/embeddings en una clase GPU T4 separada (solo invocable desde Modal, sin endpoint web).
- BD: Neon (PostgreSQL). Sin Redis/worker en esta demo.

Nombres fijos para no cambiar la URL:
  app: tax-con-fe
  función web: api

CLI Modal (PowerShell):
  $env:PYTHONIOENCODING="utf-8"
  backend/.venv/Scripts/modal.exe deploy modal_app.py > deploy_out.txt 2>&1
  # esperar 60 s entre comandos Modal
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import modal

RAIZ = Path(__file__).resolve().parent
BACKEND_LOCAL = RAIZ / "backend"
CORPUS_LOCAL = RAIZ / "corpus"
BACKEND_REMOTO = "/root/backend"
CORPUS_REMOTO = "/root/corpus"

NOMBRE_APP = "tax-con-fe"
NOMBRE_SECRETO = "chullpi-env"

# Valores por defecto = comportamiento y costo actuales. Cada escalado se
# puede fijar con una variable del secret `chullpi-env`. Modal aplica estos
# parámetros al desplegar (no en tiempo de ejecución) y los secretos de Modal
# son de solo escritura para el cliente: por eso la variable debe estar
# exportada en la sesión que ejecuta `modal deploy`.
#
# Importante: `MODAL_LLM_MIN_CONTAINERS=0` mantiene la GPU APAGADA cuando no
# hay consultas (scale-to-zero): el contenedor T4 se enciende solo al llegar
# una consulta y se apaga pasado `scaledown_window`. Subirlo a 1 dejaría la
# GPU 24/7 encendida, con costo continuo; es una decisión manual y explícita,
# no el valor por defecto.
ESCALADO_POR_DEFECTO: dict[str, int] = {
    "MODAL_API_SCALEDOWN_WINDOW": 60,
    "MODAL_LLM_SCALEDOWN_WINDOW": 300,
    "MODAL_LLM_MIN_CONTAINERS": 0,
    "MODAL_API_MAX_CONTAINERS": 1,
    "MODAL_LLM_MAX_CONTAINERS": 1,
}


def _entero_secret(nombre: str) -> int:
    """Lee un entero del entorno de despliegue; si no está, usa el valor actual."""
    defecto = ESCALADO_POR_DEFECTO[nombre]
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        return defecto
    try:
        return int(valor)
    except ValueError:
        print(
            f"[modal_app] {nombre}='{valor}' no es un entero; "
            f"se usa el valor por defecto {defecto}."
        )
        return defecto


API_SCALEDOWN_WINDOW = _entero_secret("MODAL_API_SCALEDOWN_WINDOW")
LLM_SCALEDOWN_WINDOW = _entero_secret("MODAL_LLM_SCALEDOWN_WINDOW")
LLM_MIN_CONTAINERS = _entero_secret("MODAL_LLM_MIN_CONTAINERS")
API_MAX_CONTAINERS = _entero_secret("MODAL_API_MAX_CONTAINERS")
LLM_MAX_CONTAINERS = _entero_secret("MODAL_LLM_MAX_CONTAINERS")


def _ignorar(ruta: Path) -> bool:
    partes = set(ruta.parts)
    try:
        relativa = ruta.resolve().relative_to(BACKEND_LOCAL.resolve()).as_posix()
    except ValueError:
        relativa = ruta.as_posix().lstrip("./")
    return (
        ".venv" in partes
        or "__pycache__" in partes
        or ".pytest_cache" in partes
        or ruta.suffix == ".pyc"
        or ruta.name == ".env"
        or relativa == "app/tests"
        or relativa.startswith("app/tests/")
        or relativa == "data"
        or relativa.startswith("data/")
        or relativa == "logs"
        or relativa.startswith("logs/")
    )


imagen_api = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install_from_pyproject(str(BACKEND_LOCAL / "pyproject.toml"))
    .pip_install("modal==1.7.0")
    .env(
        {
            "PYTHONPATH": BACKEND_REMOTO,
            "PYTHONUNBUFFERED": "1",
            "ENV": "production",
        }
    )
    .add_local_dir(BACKEND_LOCAL, remote_path=BACKEND_REMOTO, ignore=_ignorar)
    .add_local_file(
        str(CORPUS_LOCAL / "sitios_permitidos.yaml"),
        remote_path=f"{CORPUS_REMOTO}/sitios_permitidos.yaml",
    )
    .add_local_file(
        str(CORPUS_LOCAL / "normalizacion.yaml"),
        remote_path=f"{CORPUS_REMOTO}/normalizacion.yaml",
    )
)

# Imagen GPU: Ollama + modelos baked en build (sin endpoint web público).
imagen_llm = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("curl", "ca-certificates", "zstd")
    .pip_install("requests")
    .run_commands("curl -fsSL https://ollama.com/install.sh | sh")
    .run_commands(
        "ollama serve & "
        "pid=$!; "
        "sleep 8; "
        "ollama pull qwen3:4b-instruct-2507-q4_K_M; "
        "ollama pull nomic-embed-text; "
        "kill $pid || true; wait $pid || true"
    )
    .env(
        {
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_MODELS": "/root/.ollama/models",
        }
    )
)

app = modal.App(NOMBRE_APP)
secreto = modal.Secret.from_name(NOMBRE_SECRETO)

# Fase C — un único Modal Volume privado para archivos del asistente. Se crea
# con create_if_missing en el despliegue; la API y el escaneo comparten la
# misma nombre. No hay R2, Redis ni URLs públicas.
NOMBRE_VOLUMEN_ARCHIVOS = os.environ.get(
    "MODAL_ARCHIVOS_VOLUME", "tax-con-fe-archivos"
)
vol_archivos = modal.Volume.from_name(
    NOMBRE_VOLUMEN_ARCHIVOS, create_if_missing=True
)

# ClamAV dentro de la imagen y firmas horneadas en el build. El contenedor de
# escaneo tiene 4 GiB de RAM (3-4 GiB recomendados por ClamAV para cargar
# firmas) y se lanza con `.spawn()` desde la API, nunca dentro del request.
imagen_scan = (
    modal.Image.debian_slim(python_version="3.12")
    # En Debian, freshclam viene en `clamav-freshclam` (no existe un paquete
    # llamado `freshclam`). `ca-certificates` permite descargar por HTTPS.
    .apt_install("clamav", "clamav-freshclam", "ca-certificates")
    .run_commands(
        # Descarga las firmas durante el build. Si los servidores públicos de
        # definiciones están ocupados (código > 1), reintenta con espera.
        # Código 0 (actualizado) o 1 (ya al día) se consideran éxito. El build
        # solo falla si al final no quedó ninguna base de firmas en disco.
        "for i in 1 2 3 4 5; do "
        "freshclam; rc=$?; "
        'if [ "$rc" -le 1 ]; then echo "freshclam OK (codigo $rc)"; break; fi; '
        'echo "freshclam fallo (codigo $rc), intento $i; esperando 15s"; '
        "sleep 15; "
        "done; "
        "ls -la /var/lib/clamav/; "
        "test -s /var/lib/clamav/main.cvd -o -s /var/lib/clamav/main.cld "
        "-o -s /var/lib/clamav/daily.cvd -o -s /var/lib/clamav/daily.cld"
    )
)


PATRON_CLAVE_ARCHIVO = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"\.(pdf|docx|xlsx|txt|csv)$"
)


def clave_archivo_valida(clave: str) -> bool:
    """Acepta solo el formato real `uuid4().extension`, sin rutas ni `..`."""
    return (
        isinstance(clave, str)
        and PATRON_CLAVE_ARCHIVO.fullmatch(clave) is not None
    )


def _detalle_seguro(texto: str, limite: int = 240) -> str:
    """Colapsa saltos de línea y acota el detalle; nunca incluye contenido."""
    return " ".join(texto.split())[:limite]


@app.function(
    image=imagen_scan,
    volumes={"/archivos": vol_archivos},
    cpu=1,
    memory=4096,
    timeout=600,
)
def escanear_archivo(clave: str) -> dict:
    """Escanea con ClamAV un objeto del Volume; devuelve solo ids y estados."""
    import subprocess
    from pathlib import Path

    if not clave_archivo_valida(clave):
        return {"resultado": "error", "firmas": "clamav", "detalle": "clave_invalida"}
    ruta = Path("/archivos") / clave
    try:
        vol_archivos.reload()
        version = subprocess.run(
            ["clamscan", "--version"], capture_output=True, text=True, timeout=60
        ).stdout.strip()
        resultado = subprocess.run(
            ["clamscan", "--no-summary", "--infected", str(ruta)],
            capture_output=True,
            text=True,
            timeout=480,
        )
        if resultado.returncode == 0:
            estado = "limpio"
            detalle = None
        elif resultado.returncode == 1:
            estado = "infectado"
            detalle = "amenaza_detectada"
        else:
            estado = "error"
            error = _detalle_seguro(resultado.stderr or "")
            detalle = (
                f"clamscan_codigo_{resultado.returncode}: "
                f"{error or 'sin_stderr'}"
            )
        return {"resultado": estado, "firmas": version, "detalle": detalle}
    except Exception as exc:
        mensaje = _detalle_seguro(str(exc)) or "sin_detalle"
        detalle = f"{type(exc).__name__}: {mensaje}"
        return {"resultado": "error", "firmas": "clamav", "detalle": detalle[:280]}


@app.function(
    image=imagen_scan,
    volumes={"/archivos": vol_archivos},
    cpu=1,
    memory=4096,
    timeout=600,
)
def probar_volumen() -> dict:
    """Prueba real: escribe texto limpio y EICAR en el Volume, escanea y borra."""
    import json
    import time
    from uuid import uuid4

    eicar = (
        "X5O!P%@AP[4"
        + r"\PZX54(P^)7CC)7}$"
        + "EICAR-STANDARD-"
        + "ANTIVIRUS-TEST-FILE!"
        + "$H+H*"
    ).encode("ascii")
    muestras = {
        "texto_limpio": b"Texto limpio para comprobar el escaneo en Modal.",
        "eicar": eicar,
    }
    claves = {
        "texto_limpio": f"{uuid4()}.txt",
        "eicar": f"{uuid4()}.txt",
    }
    destino = Path("/archivos")
    salida: dict = {"resultados": {}}
    try:
        for nombre, contenido in muestras.items():
            (destino / claves[nombre]).write_bytes(contenido)
        vol_archivos.commit()
        for nombre, clave in claves.items():
            inicio = time.perf_counter()
            resultado = escanear_archivo.remote(clave)
            salida["resultados"][nombre] = {
                "clave": clave,
                **resultado,
                "bloqueado": resultado.get("resultado") == "infectado",
                "segundos": round(time.perf_counter() - inicio, 3),
            }
    finally:
        restantes = []
        for clave in claves.values():
            ruta = destino / clave
            try:
                ruta.unlink()
            except FileNotFoundError:
                pass
            if ruta.exists():
                restantes.append(clave)
        vol_archivos.commit()
        salida["limpieza"] = {"archivos_restantes": restantes}
    print(json.dumps(salida, ensure_ascii=False))
    return salida


@app.function(image=imagen_scan, cpu=1, memory=4096, timeout=600)
def probar_clamav() -> dict:
    """Escanea EICAR y texto limpio desde memoria, sin archivos locales."""
    import json
    import subprocess
    import time

    inicio_total = time.perf_counter()
    version = subprocess.run(
        ["clamscan", "--version"], capture_output=True, text=True, timeout=60
    ).stdout.strip()
    eicar = (
        "X5O!P%@AP[4"
        + r"\PZX54(P^)7CC)7}$"
        + "EICAR-STANDARD-"
        + "ANTIVIRUS-TEST-FILE!"
        + "$H+H*"
    ).encode("ascii")
    muestras = {
        "eicar": eicar,
        "texto_limpio": b"Texto limpio para comprobar el antivirus en Modal.",
    }
    salida = {"firmas": version, "muestras": {}}
    for nombre, contenido in muestras.items():
        inicio = time.perf_counter()
        resultado = subprocess.run(
            ["clamscan", "--no-summary", "--infected", "-"],
            input=contenido,
            capture_output=True,
            timeout=480,
        )
        if resultado.returncode not in (0, 1):
            detalle = resultado.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"clamscan fallo para {nombre} (codigo {resultado.returncode}): {detalle}"
            )
        estado = "infectado" if resultado.returncode == 1 else "limpio"
        salida["muestras"][nombre] = {
            "resultado": estado,
            "bloqueado": estado == "infectado",
            "segundos": round(time.perf_counter() - inicio, 3),
        }
    salida["total_segundos"] = round(time.perf_counter() - inicio_total, 3)
    print(json.dumps(salida, ensure_ascii=False))
    return salida


@app.cls(
    image=imagen_llm,
    secrets=[secreto],
    gpu="T4",
    cpu=2,
    memory=8192,
    timeout=600,
    # Presentación: 5 min para tolerar el arranque en frío. Volver a 120 al terminar.
    scaledown_window=LLM_SCALEDOWN_WINDOW,
    min_containers=LLM_MIN_CONTAINERS,
    max_containers=LLM_MAX_CONTAINERS,
)
class Llm:
    """LLM/embeddings en GPU.

    Sin endpoint web: solo se invoca desde otras funciones Modal mediante
    `.remote()` (requiere autenticación del workspace Modal), no por HTTP público.
    """

    @modal.enter()
    def iniciar(self) -> None:
        import subprocess
        import time

        import requests

        self._calentado = False
        # Slots paralelos de Ollama: 1 = comportamiento actual (una consulta a
        # la vez). Se puede subir con la variable OLLAMA_NUM_PARALLEL del secret.
        paralelos = os.environ.get("OLLAMA_NUM_PARALLEL", "1").strip() or "1"
        entorno = dict(os.environ)
        entorno["OLLAMA_NUM_PARALLEL"] = paralelos
        self._proc = subprocess.Popen(["ollama", "serve"], env=entorno)
        for _ in range(120):
            try:
                r = requests.get("http://127.0.0.1:11434/api/tags", timeout=2)
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Ollama no arrancó a tiempo")

        self.model = os.environ.get(
            "LLM_MODEL", "qwen3:4b-instruct-2507-q4_K_M"
        )
        self.embed_model = os.environ.get("EMBED_MODEL", "nomic-embed-text")

        # Asegura modelos (por si el cache de build no los incluyó).
        r = requests.get("http://127.0.0.1:11434/api/tags", timeout=10)
        nombres = {m.get("name", "") for m in r.json().get("models", [])}
        if not any(self.model in n for n in nombres):
            subprocess.run(["ollama", "pull", self.model], check=True, timeout=900)
        if not any(self.embed_model in n for n in nombres):
            subprocess.run(
                ["ollama", "pull", self.embed_model], check=True, timeout=600
            )

        # Carga real de ambos modelos y primer procesamiento, para que el
        # arranque en frío ocurra aquí y no en la primera pregunta.
        self._calentar_modelos()
        self._calentado = True

    def _calentar_modelos(self) -> None:
        """Precalienta los modelos una sola vez (en el arranque del contenedor)."""
        import os
        import requests

        if getattr(self, "_calentado", False):
            return

        # Embeddings cortos; nomic-embed-text solo soporta 2048 de contexto.
        requests.post(
            "http://127.0.0.1:11434/api/embed",
            json={
                "model": self.embed_model,
                "input": ["calentamiento"],
                "keep_alive": "10m",
                "options": {"num_ctx": 2048},
            },
            timeout=120,
        ).raise_for_status()

        # Chat con ~600 tokens y respuesta corta, con el num_ctx de producción.
        # Usa LLM_NUM_CTX (por defecto 8192) para que warmup y chat usen EXACTAMENTE
        # el mismo num_ctx y Ollama no recargue el modelo en la primera pregunta.
        num_ctx = int(os.environ.get("LLM_NUM_CTX", "8192"))
        texto = "Texto de calentamiento para cargar el modelo en memoria. " * 45
        requests.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": self.model,
                "messages": [{"role": "user", "content": texto}],
                "stream": False,
                "think": False,
                "keep_alive": "10m",
                "options": {
                    "temperature": 0,
                    "seed": 42,
                    "num_ctx": num_ctx,
                    "num_predict": 8,
                },
            },
            timeout=300,
        ).raise_for_status()

    @modal.method()
    def warmup(self) -> str:
        """Confirma el estado del contenedor: no vuelve a calentar los modelos.

        El calentamiento real ocurre en `iniciar` (una sola vez por
        contenedor), así que `/asistente/calentar` no relanza nada si ya está
        caliente.
        """
        return "caliente" if getattr(self, "_calentado", False) else "iniciando"

    @modal.method()
    def chat(
        self,
        messages: list[dict],
        schema: dict | None = None,
        think: bool = False,
        num_ctx: int | None = None,
        timeout_seconds: float = 120.0,
        seed: int | None = None,
    ) -> dict:
        import os
        import requests

        # Usa LLM_NUM_CTX (por defecto 8192) si no se pasa explícitamente.
        # Esto asegura que warmup y chat usen EXACTAMENTE el mismo num_ctx.
        if num_ctx is None:
            num_ctx = int(os.environ.get("LLM_NUM_CTX", "8192"))
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": think,
            "keep_alive": "5m",
            "options": {"temperature": 0, "num_ctx": num_ctx},
        }
        if seed is not None:
            payload["options"]["seed"] = int(seed)
        if schema is not None:
            payload["format"] = schema
        resp = requests.post(
            "http://127.0.0.1:11434/api/chat",
            json=payload,
            timeout=timeout_seconds,
        )
        resp.raise_for_status()
        body = resp.json()
        content = body.get("message", {}).get("content", "")
        return {"content": content, "model": self.model}

    @modal.method()
    def embed(
        self, textos: list[str], timeout_seconds: float = 120.0
    ) -> dict:
        import requests

        resp = requests.post(
            "http://127.0.0.1:11434/api/embed",
            json={
                "model": self.embed_model,
                "input": textos,
                "keep_alive": "5m",
                "options": {"num_ctx": 2048},
            },
            timeout=timeout_seconds,
        )
        resp.raise_for_status()
        return {
            "embeddings": resp.json().get("embeddings", []),
            "model": self.embed_model,
        }

    @modal.exit()
    def apagar(self) -> None:
        try:
            self._proc.terminate()
        except Exception:
            pass


@app.function(
    image=imagen_api,
    secrets=[secreto],
    cpu=1,
    memory=2048,
    timeout=300,
    scaledown_window=API_SCALEDOWN_WINDOW,
    max_containers=API_MAX_CONTAINERS,
    volumes={"/archivos": vol_archivos},
)
@modal.asgi_app()
def api():
    """API FastAPI (CPU). Llama a la clase Llm (GPU) solo cuando se consulta el asistente."""
    if BACKEND_REMOTO not in sys.path:
        sys.path.insert(0, BACKEND_REMOTO)

    from app.main import app as fastapi_app

    return fastapi_app


@app.function(
    image=imagen_api,
    secrets=[secreto],
    timeout=900,
)
def migrar(seed: bool = False) -> None:
    """Aplica migraciones reales y crea superadmins indicados."""
    entorno = dict(__import__("os").environ)
    entorno["PYTHONPATH"] = BACKEND_REMOTO
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_REMOTO,
        env=entorno,
        check=True,
    )
    if seed:
        subprocess.run(
            [sys.executable, "scripts/seed.py"],
            cwd=BACKEND_REMOTO,
            env=entorno,
            check=True,
        )

    correos = entorno.get("SUPERADMIN_EMAILS", "").strip()
    if correos:
        subprocess.run(
            [
                sys.executable,
                "scripts/crear_superadmin.py",
                "--emails",
                correos,
            ],
            cwd=BACKEND_REMOTO,
            env=entorno,
            check=True,
        )
