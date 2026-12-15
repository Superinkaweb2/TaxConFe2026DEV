# Tax con Fe

Plataforma web multi-cliente para **FF Asesoría Fiscal (Perú)** que automatiza el cumplimiento tributario mensual (PDT 621 y PDT 617) y ofrece un **chat consultor con IA** sobre normativa tributaria.

- **Nombre comercial:** Tax con Fe
- **Identificador técnico interno:** chullpi
- **Diseño completo:** [`docs/DISENO.md`](docs/DISENO.md)
- **Lista de tareas:** [`docs/TAREAS.md`](docs/TAREAS.md)

---

## Arquitectura en un diagrama de texto

```
┌──────────────────┐   HTTPS/JWT+MFA   ┌─────────────────────────────┐
│  Next.js (UI)    │──────────────────▶│  FastAPI (API, sin estado)  │
│  Carga · Alertas │◀──────────────────│  Auth · RBAC · Validación   │
│  Casillas · Chat │   SSE (progreso   └───┬───────────┬─────────────┘
└──────────────────┘   y chat stream)      │           │
                                            │ encola    │ lee/escribe (RLS por empresa)
                                            ▼           ▼
                                    ┌────────────┐  ┌──────────────────────────┐
                                    │ Redis      │  │ PostgreSQL 16 + pgvector │
                                    │ (colas)    │  │ comprobantes · alertas · │
                                    └─────┬──────┘  │ casillas · bitácora ·    │
                                          │         │ fuentes + chunks vector  │
                     ┌────────────────────┼───────┐ └──────────▲───────────────┘
                     ▼                    ▼       ▼            │
             ┌──────────────┐   ┌──────────────┐ ┌─────────────┐│
             │ Worker import│   │ Worker engine│ │ Worker rag  ││
             │ parse+normal.│   │ cruces+621/17│ │ ingesta     │┘
             └──────┬───────┘   └──────────────┘ └──────────┬──────┘
                    ▼                                       ▼
             ┌──────────────┐                        ┌───────────────┐
             │ MinIO / S3   │                        │ Ollama (local)│◀── FastAPI /chat
             │ archivos     │                        │ o LLM nube    │    (solo lectura)
             └──────────────┘                        └───────────────┘
```

### Frontera dura Nivel 1 / Nivel 2
- **Nivel 1** (`app/engine`, `app/ingestion`): NO usa IA. Motor de reglas puras, alertas, cálculos PDT.
- **Nivel 2** (`app/rag`): Solo lectura. Asistente con citas validadas. Todo texto de IA es borrador que requiere aprobación humana.

---

## Estructura de carpetas (monorepo)

```
PROYECTO_IA/
├── backend/
│   ├── app/
│   │   ├── core/          # Config, BD, seguridad, auth
│   │   ├── api/           # Endpoints FastAPI (cargas, alertas, chat, empresas, usuarios)
│   │   ├── ingestion/     # Parsers (RCE, RVIE, Contanet), normalización, COPY
│   │   ├── engine/        # Reglas de cruce, PDT 621/617, registry
│   │   ├── alerts/        # Alertas roja/ámbar/verde, bitácora
│   │   ├── rag/           # Asistente: ingesta, recuperación, validación, web, normalizador
│   │   ├── workers/       # ARQ workers (import, engine, rag)
│   │   └── tests/         # Tests unitarios e integración
│   ├── migrations/        # Alembic (versiones de BD)
│   ├── scripts/           # Scripts de seed, ingesta, superadmin, despliegue
│   ├── pyproject.toml     # Dependencias Python
│   └── alembic.ini
├── frontend/
│   ├── src/
│   │   ├── app/           # Next.js App Router (páginas por ruta)
│   │   ├── components/    # Componentes React reutilizables
│   │   └── lib/           # Utilidades (API client, auth, marcadores, asistente)
│   ├── package.json
│   └── next.config.ts
├── corpus/
│   ├── oficial/           # Fuentes normativas oficiales (PDF/TXT/MD + .meta.yaml)
│   └── prueba/            # Corpus de prueba para desarrollo
├── docs/
│   ├── DISENO.md          # Diseño técnico completo
│   ├── TAREAS.md          # Lista de tareas por día
│   ├── DESPLIEGUE.md      # Guía de despliegue demo (Vercel + Modal + Neon + Auth0)
│   ├── MAPA_DEL_PROYECTO.md  # Este archivo: mapa de carpetas y archivos clave
│   └── AVANCE.md          # Registro de avance para gerente
├── modal_app.py           # Despliegue Modal (API CPU + clase Llm GPU)
├── docker-compose.yml     # Postgres + Redis + MinIO (local)
├── .env.example           # Variables de entorno ejemplo
├── .env.modal.example     # Variables para secret Modal ejemplo
├── frontend/.env.example  # Variables frontend ejemplo
├── AGENTS.md              # Reglas para agentes de desarrollo
└── backend/scripts/subir_todo.bat  # Push a ambos remotes
```

---

## Instalación local paso a paso (Windows 11)

### Requisitos previos
- Docker Desktop instalado y corriendo
- Python 3.11+
- Node.js 18+
- Ollama instalado (`ollama pull qwen3:4b-instruct-2507-q4_K_M` y `ollama pull nomic-embed-text`)

### 1. Clonar y configurar variables
```bat
git clone https://github.com/enriquedlg005dev-ops/tax-con-fe.git
cd tax-con-fe
copy .env.example .env
copy frontend\.env.example frontend\.env
```
Edita `.env` si necesitas cambiar puertos o credenciales locales.

### 2. Levantar servicios base
```bat
docker compose up -d
```
Esto levanta PostgreSQL (puerto 5432), Redis (6379) y MinIO (9000).

### 3. Backend
```bat
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -e .
alembic upgrade head
python scripts/seed.py
uvicorn app.main:app --reload
```
API disponible en `http://localhost:8000` · Swagger en `/docs`

### 4. Worker (para cargas y cruces)
```bat
# En otra terminal
cd backend
.venv\Scripts\activate
arq app.workers.settings.WorkerSettings
```

### 5. Frontend
```bat
cd frontend
npm install
npm run dev
```
Web disponible en `http://localhost:3000`

### 6. Ollama (para RAG local)
```bat
ollama serve
# En otra terminal
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama pull nomic-embed-text
```

---

## Variables de entorno

Solo se listan los **nombres**, su propósito y **dónde se configuran**. Los valores reales van en cada servicio, nunca en el repo.

| Variable | Para qué sirve | Dónde se configura |
|----------|----------------|-------------------|
| `DATABASE_URL_OWNER` | Conexión dueño (migraciones) | Modal secret `chullpi-env`, `.env` local |
| `DATABASE_URL_APP` | Conexión app (rol sin BYPASSRLS) | Modal secret `chullpi-env`, `.env` local |
| `DATABASE_URL_RAG` | Conexión RAG (solo lectura) | Modal secret `chullpi-env`, `.env` local |
| `REDIS_URL` | Colas ARQ (cargas/cruces) | `.env` local (NO en demo Modal) |
| `JWT_SECRET` | Firmar tokens de acceso | Modal secret `chullpi-env`, `.env` local |
| `CORS_ORIGINS` | Orígenes permitidos (frontend) | Modal secret `chullpi-env`, `.env` local |
| `AUTH0_DOMAIN` | Tenant Auth0 | Modal secret `chullpi-env`, Vercel, `.env` local |
| `AUTH0_CLIENT_ID` | Client ID Auth0 | Modal secret `chullpi-env`, Vercel, `.env` local |
| `LLM_PROVIDER` | Proveedor LLM (`ollama` o `modal`) | Modal secret `chullpi-env`, `.env` local |
| `LLM_MODEL` | Modelo LLM (ej. `qwen3:4b-instruct-2507-q4_K_M`) | Modal secret `chullpi-env`, `.env` local |
| `EMBED_PROVIDER` | Proveedor embeddings | Modal secret `chullpi-env`, `.env` local |
| `EMBED_MODEL` | Modelo embeddings (ej. `nomic-embed-text`) | Modal secret `chullpi-env`, `.env` local |
| `LLM_NUM_CTX` | Ventana de contexto (tokens, ej. 8192) | Modal secret `chullpi-env`, `.env` local |
| `LLM_THINK` | Activar thinking del modelo | Modal secret `chullpi-env`, `.env` local |
| `WEB_RETRIEVAL_ENABLED` | Habilitar búsqueda web oficial | Modal secret `chullpi-env`, `.env` local |
| `WEB_SEARCH_PROVIDER` | Proveedor búsqueda (`auto`, `gobpe`, `bing`, `off`) | Modal secret `chullpi-env`, `.env` local |
| `NEXT_PUBLIC_API_URL` | URL pública de la API (Modal) | Vercel, `frontend/.env` |
| `NEXT_PUBLIC_AUTH0_DOMAIN` | Dominio Auth0 (público) | Vercel, `frontend/.env` |
| `NEXT_PUBLIC_AUTH0_CLIENT_ID` | Client ID Auth0 (público) | Vercel, `frontend/.env` |
| `SUPERADMIN_EMAILS` | Correos superadmin iniciales | Modal secret `chullpi-env`, `.env` local |

> **Archivos de ejemplo:** `.env.example`, `.env.modal.example`, `frontend/.env.example` tienen todas las variables con valores de ejemplo.

---

## Cómo desplegar (demo cloud: Vercel + Modal + Neon + Auth0)

### Orden recomendado
1. **Neon**: Crear proyecto PostgreSQL + pgvector. Aplicar migraciones (`modal run modal_app.py::migrar`). Ingestar corpus (`backend\scripts\ingestar_neon.bat`).
2. **Modal**: Crear secret `chullpi-env` con variables de la tabla anterior. `modal deploy modal_app.py`.
3. **Auth0**: Crear aplicación SPA, configurar callbacks/logout/orígenes de Vercel.
4. **Vercel**: Importar repo GitHub, Root Directory `frontend`, configurar variables `NEXT_PUBLIC_*`. Cada `git push` redespliega.

### Detalles por servicio

**Neon (BD)**
- Plan gratuito. Extensiones: `vector`, `pg_trgm`, `unaccent`, `citext`.
- Roles creados por migraciones: `chullpi_app` (DML, sin BYPASSRLS), `chullpi_rag` (solo SELECT + INSERT auditoría).
- Ingestar corpus desde PC local (usa Ollama local para embeddings):
  ```bat
  backend\scripts\ingestar_neon.bat
  ```

**Modal (API + GPU)**
- `modal_app.py` define: app `tax-con-fe`, función web `api` (CPU scale-to-zero), clase `Llm` (GPU T4 scale-to-zero, sin endpoint público).
- Secret `chullpi-env` con todas las variables (ver tabla arriba).
- Desplegar:
  ```powershell
  $env:PYTHONIOENCODING="utf-8"
  backend/.venv/Scripts/modal.exe deploy modal_app.py > deploy_out.txt 2>&1
  # Esperar ~60 segundos
  ```
- Migrar (solo si hay migraciones nuevas):
  ```powershell
  backend/.venv/Scripts/modal.exe run modal_app.py::migrar > migrar_out.txt 2>&1
  ```

**Auth0**
- Aplicación tipo SPA (Next.js).
- Allowed Callback URLs: `https://TU-FRONTEND.vercel.app/auth0-callback`
- Allowed Logout URLs: `https://TU-FRONTEND.vercel.app`
- Allowed Web Origins: `https://TU-FRONTEND.vercel.app`

**Vercel (Frontend)**
- Importar repo, Root Directory: `frontend`.
- Variables `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_AUTH0_DOMAIN`, `NEXT_PUBLIC_AUTH0_CLIENT_ID`, `NEXT_PUBLIC_AUTH0_AUDIENCE`.
- Push a `master` → redeploy automático.

---

## Cómo subir cambios a los dos repositorios

El proyecto tiene **dos remotes**:

| Remote | Cuenta | Rama | Qué hace |
|--------|--------|------|----------|
| `origin` | Desarrollador (`enriquedlg005dev-ops/tax-con-fe`) | `master` | Conectado a Vercel: push → redeploy frontend |
| `empresa` | Gerente (`Superinkaweb2/TaxConFe2026DEV`) | `main` | Copia del proyecto para el gerente |

**Comando único (desde la raíz):**
```bat
backend\scripts\subir_todo.bat
```
Equivale a:
```bat
git push origin master
git push empresa master:main
```

> **Importante:** Modal, Neon y Auth0 **no dependen del repositorio**. Un push no los actualiza. Modal se despliega a mano (`modal deploy`), Neon conserva su BD y Auth0 su configuración.

---

## Qué funciona hoy y qué NO

### ✅ Funciona (demo cloud y local)
- **Asistente RAG** con citas validadas (corpus + web oficial)
- Normalización de consultas (tildes, sinónimos aprobados, typos)
- Resolución directa de enlaces y cronogramas SUNAT sin LLM
- Marcadores clicables `[F1]`, `[F2]` en respuestas
- Limpieza de texto web (menús, navegación, boilerplate)
- Presupuesto de tokens y reintento ante contexto excedido
- UI: login Auth0, lista de empresas, asistente, alertas, casillas (solo lectura)
- Multi-tenant con RLS, auditoría append-only, idempotencia por hash

### ❌ NO funciona en demo cloud (requiere Redis + Worker ARQ)
- **Cargas de archivos** (RCE, RVIE, Contanet, Excel)
- **Cruces y alertas** (ERP vs SIRE, RUC padrón, duplicados, fechas)
- **Cálculo PDT 621 / 617** con traza por casilla
- Cualquier proceso pesado que vaya a cola ARQ

> En local **SÍ funcionan** si levantas Redis y el worker: `docker compose up -d` + `arq app.workers.settings.WorkerSettings`

---

## Costos y cómo apagar todo (mínimo gasto)

| Servicio | Plan | Costo aprox. | Cómo apagar |
|----------|------|--------------|-------------|
| **Modal** | CPU + GPU T4 scale-to-zero | $0 si no hay tráfico | Borrar app/secret en Modal Dashboard o no hacer `modal deploy` |
| **Neon** | Gratuito (0.5 GB) | $0 | Se suspende por inactividad; o borrar proyecto |
| **Vercel** | Hobby | $0 | No hacer push; o borrar proyecto |
| **Auth0** | Gratuito (hasta 7k MAU) | $0 | No usar; o borrar tenant |

**Recomendación:** No ejecutes `modal deploy` repetidamente; no hagas pruebas en bucle; apaga/borra el despliegue Modal si no se usa.

---

## Solución de problemas frecuentes

| Problema | Qué revisar |
|----------|-------------|
| **CORS en navegador** | `CORS_ORIGINS` en Modal (URL exacta de Vercel, sin `/` final) → redeploy Modal |
| **401/403 Auth0** | Dominio/Client/Audience en Auth0 y Vercel; usuario existe y está permitido |
| **Asistente tarda mucho la primera vez** | Arranque en frío de GPU T4 (normal, 2-3 min). Prueba de nuevo. |
| **Timeout del LLM** | `LLM_TIMEOUT_SECONDS` en Modal; carga de Modal; logs de Modal |
| **"No hay evidencia" / respuesta vacía** | Corpus no ingestado en Neon o embeddings inconsistentes. Re-ejecutar `ingestar_neon.bat` |
| **Cargas/cruces no funcionan** | Esperado en demo (sin Redis/worker). En local: levanta Redis + worker. |
| **Error de conexión BD** | `DATABASE_URL_*` con `?ssl=require` en Neon; roles existen. |
| **Modal CLI en Windows** | Usa `$env:PYTHONIOENCODING="utf-8"`, redirige salida a archivo, espera 60s entre comandos. |

---

## Enlaces a los demás documentos

- [`docs/DISENO.md`](docs/DISENO.md) — Diseño técnico completo (arquitectura, BD, pipeline RAG, plan 7 días)
- [`docs/TAREAS.md`](docs/TAREAS.md) — Lista de tareas por día y fase
- [`docs/DESPLIEGUE.md`](docs/DESPLIEGUE.md) — Guía detallada de despliegue demo
- [`docs/MAPA_DEL_PROYECTO.md`](docs/MAPA_DEL_PROYECTO.md) — Mapa de carpetas y archivos clave (este archivo)
- [`docs/AVANCE.md`](docs/AVANCE.md) — Registro de avance para gerente
- [`docs/SERVICIOS_EXTERNOS.md`](docs/SERVICIOS_EXTERNOS.md) — Servicios externos, cuentas y costos
- [`AGENTS.md`](AGENTS.md) — Reglas para agentes de desarrollo
