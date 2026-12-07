# CHULLPI — Reglas para el agente de desarrollo

Plataforma web multi-cliente para FF Asesoría Fiscal (Perú): automatiza el cumplimiento tributario mensual (PDT 621 y PDT 617) y ofrece un chat consultor con IA.
El nombre comercial es "Tax con Fe"; los identificadores técnicos internos conservan "chullpi".
Diseño completo: `docs/DISENO.md`. Lista de tareas: `docs/TAREAS.md`.

## Cómo trabajar
- Haz SOLO la tarea que te pida el usuario. No adelantes otras tareas ni "mejores" archivos fuera del alcance.
- Antes de programar, lee la sección de `docs/DISENO.md` que se te indique.
- Al terminar: ejecuta los tests/comandos de aceptación de la tarea y muestra el resultado real. Si fallan, corrige; no declares terminado sin que pasen.
- Cambios pequeños y commits claros (`git commit -m "T1.2: alembic async"`).
- Si falta información (una fórmula de casilla, una tasa, un formato de archivo), DETENTE y pregunta. Nunca inventes reglas tributarias, tasas, fórmulas, números de norma ni citas legales.
- Entorno del usuario: Windows 11, terminal cmd/PowerShell. Usa comandos compatibles (venv: `.venv\Scripts\activate`). Rutas con `/` en el código.
- Memoria limitada (~5 GB libres): no levantes servicios extra ni cargues modelos grandes.

## Reglas NO negociables
1. **Nivel 1 (`app/engine`, `app/ingestion`) NO usa IA.** Nunca importa `app.rag`, ni clientes LLM, ni embeddings. Si algo no cuadra, el motor NO lo corrige: crea una alerta (roja/ámbar/verde) y registra en bitácora.
2. **Nivel 2 (`app/rag`) es solo lectura.** Usa un rol de BD de solo lectura. Nunca presenta declaraciones, ejecuta pagos ni envía nada al cliente. Todo texto de IA hacia el cliente es un borrador que requiere aprobación humana registrada.
3. **Multi-tenant:** toda tabla de negocio lleva `empresa_id` y tiene Row Level Security. La API usa el rol `chullpi_app` (sin BYPASSRLS), NUNCA el dueño/superusuario, porque estos ignoran RLS. Cada request hace `SET LOCAL app.empresa_ids = '...'`.
4. **Auditoría:** toda carga, modificación o aprobación de una cifra escribe en `bitacora` (solo INSERT, nunca UPDATE/DELETE).
5. **Idempotencia:** cargas por `sha256`, cálculos por `hash_inputs`. Reintentar no duplica datos.
6. **Reproducibilidad:** reglas y motor llevan versión. Cada casilla guarda su `traza`.
7. **LLM y embeddings van detrás de interfaces** (`LLMProvider`, `EmbeddingProvider`). Configuración por `.env`, sin nombres de modelo escritos en el código.
8. **RAG con cero alucinaciones:** respuestas con citas validadas por código contra los fragmentos recuperados; si no hay evidencia, abstención. Las fuentes de nivel 5 nunca se citan.
9. **Dinero:** `numeric(18,2)` en BD y `Decimal` en Python. Nunca `float`.
10. **Procesos pesados** (importar, cruzar, calcular, ingestar) van a workers ARQ, no dentro del request de la API.
11. **Verificación de metadatos:** `verificado: true` solo lo pone un script tras una respuesta humana escrita (`scripts/confirmar_corpus.py` o `scripts/importar_fuentes.py --confirmar-lote`). El agente NUNCA lo pone.

## Stack
Python 3.11+, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic, pydantic-settings, pandas/openpyxl, ARQ + Redis, MinIO (S3), PostgreSQL 16 + pgvector, Ollama (`qwen2.5:3b`, `nomic-embed-text`) en desarrollo, Next.js (App Router) + Tailwind, pytest.

## Estructura (monorepo)
```
backend/app/{core,api,ingestion,engine,alerts,rag,workers,tests}
backend/migrations/
frontend/
corpus/  infra/  docs/
```
`engine/` contiene `rules/`, `pdt621/`, `pdt617/`, `registry.py`. `rag/` contiene `providers/`, `ingest.py`, `retrieve.py`, `prompts.py`, `validate.py`.

## Comandos
```
docker compose up -d                          # postgres, redis, minio
cd backend && .venv\Scripts\activate
uvicorn app.main:app --reload                 # API
arq app.workers.settings.WorkerSettings       # worker
alembic upgrade head                          # migraciones
pytest -q                                     # tests
cd frontend && npm run dev                    # web
```

## Convenciones
- Nombres de tablas y dominio en español (`empresa`, `comprobante`, `alerta`); código técnico en inglés.
- Comentarios y textos de la interfaz en español.
- Tipos y validación con Pydantic. Funciones del motor puras y con tests unitarios.
- Cada regla del motor: un archivo, un `codigo`, una `version`, una descripción y su test.
- Nunca subir `.env`, archivos de clientes ni datos reales al repositorio.
