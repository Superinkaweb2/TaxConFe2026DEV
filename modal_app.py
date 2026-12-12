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
        "ollama pull qwen3:4b; "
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


@app.cls(
    image=imagen_llm,
    secrets=[secreto],
    gpu="T4",
    cpu=2,
    memory=8192,
    timeout=600,
    scaledown_window=120,
    max_containers=1,
)
class Llm:
    """LLM/embeddings en GPU.

    Sin endpoint web: solo se invoca desde otras funciones Modal mediante
    `.remote()` (requiere autenticación del workspace Modal), no por HTTP público.
    """

    @modal.enter()
    def iniciar(self) -> None:
        import os
        import subprocess
        import time

        import requests

        self._proc = subprocess.Popen(["ollama", "serve"])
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

        # Asegura modelos (por si el cache de build no los incluyó).
        r = requests.get("http://127.0.0.1:11434/api/tags", timeout=10)
        nombres = {m.get("name", "") for m in r.json().get("models", [])}
        if not any("qwen3:4b" in n for n in nombres):
            subprocess.run(["ollama", "pull", "qwen3:4b"], check=True, timeout=900)
        if not any("nomic-embed-text" in n for n in nombres):
            subprocess.run(
                ["ollama", "pull", "nomic-embed-text"], check=True, timeout=600
            )

        self.model = os.environ.get("LLM_MODEL", "qwen3:4b")
        self.embed_model = os.environ.get("EMBED_MODEL", "nomic-embed-text")

    @modal.method()
    def chat(
        self,
        messages: list[dict],
        schema: dict | None = None,
        think: bool = False,
        num_ctx: int = 4096,
        timeout_seconds: float = 120.0,
    ) -> dict:
        import requests

        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": think,
            "keep_alive": "5m",
            "options": {"temperature": 0, "num_ctx": num_ctx},
        }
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
            json={"model": self.embed_model, "input": textos, "keep_alive": "5m"},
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
    scaledown_window=60,
    max_containers=1,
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
def migrar() -> None:
    """Aplica migraciones reales y crea superadmins indicados."""
    entorno = dict(__import__("os").environ)
    entorno["PYTHONPATH"] = BACKEND_REMOTO
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_REMOTO,
        env=entorno,
        check=True,
    )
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
