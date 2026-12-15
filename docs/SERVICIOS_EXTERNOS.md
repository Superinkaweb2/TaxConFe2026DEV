# Servicios Externos — Tax con Fe (chullpi)

Lista de servicios que usa el proyecto, para qué sirve cada uno, qué cuenta lo posee hoy, plan/costo aproximado y qué credencial necesita. **Sin valores reales**.

---

## 1. Vercel (Frontend)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Hospeda el frontend Next.js (App Router + Tailwind). Redeploy automático en cada `git push` a `master` en GitHub. |
| **Cuenta actual** | Cuenta del desarrollador (`enriquedlg005dev-ops`). Proyecto conectado al repo `tax-con-fe`. |
| **Plan / Costo aprox.** | Plan **Hobby** (gratuito). Incluye builds, edge functions, analytics básico. |
| **Credencial que necesita** | Token de acceso de Vercel (para CLI si se usa) o conexión OAuth GitHub → Vercel. Variables de entorno `NEXT_PUBLIC_*` se configuran en Dashboard del proyecto. |

---

## 2. Modal (API + GPU)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Ejecuta la API FastAPI (función web `api`, CPU scale-to-zero) y la clase `Llm` (GPU T4 scale-to-zero) con Ollama + modelos (`qwen3:4b-instruct-2507-q4_K_M`, `nomic-embed-text`). **Sin endpoint público GPU**: la API llama a `Llm.chat.remote()` y `Llm.embed.remote()` autenticado por Modal. |
| **Cuenta actual** | Cuenta del desarrollador. App `tax-con-fe`. |
| **Plan / Costo aprox.** | **Gratuito** (cuota mensual de CPU/GPU segundos). Scale-to-zero: no cobra si no hay tráfico. GPU T4 ~$0.50/hora solo mientras se usa. |
| **Credencial que necesita** | Modal CLI autenticado (`modal token new`). Secret `chullpi-env` en Modal Dashboard con todas las variables de entorno (ver `DESPLIEGUE.md` §1A). **Nunca** poner secretos en el repo. |

---

## 3. Neon (Base de datos PostgreSQL + pgvector)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Base de datos PostgreSQL 16 con extensiones `vector`, `pg_trgm`, `unaccent`, `citext`. Almacena: empresas, usuarios, cargas, comprobantes (particionados), alertas, casillas PDT, bitácora, fuentes normativas + chunks vectoriales (HNSW). |
| **Cuenta actual** | Cuenta del desarrollador. Proyecto Neon con base `neondb`. |
| **Plan / Costo aprox.** | Plan **Free** (0.5 GB almacenamiento, 1 vCPU, 4 GB RAM, suspende por inactividad). Suficiente para demo y desarrollo. |
| **Credencial que necesita** | 3 cadenas de conexión (format `postgresql+asyncpg://USER:PASSWORD@HOST/neondb?ssl=require`):<br>- `DATABASE_URL_OWNER` (rol dueño, para migraciones `alembic upgrade head`)<br>- `DATABASE_URL_APP` (rol `chullpi_app`, sin BYPASSRLS, usa RLS por `empresa_id`)<br>- `DATABASE_URL_RAG` (rol `chullpi_rag`, solo SELECT + INSERT auditoría)<br>Se guardan en **Modal secret `chullpi-env`** y en `.env` local. |

---

## 4. Auth0 (Autenticación / Identidad)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Proveedor de identidad (login). La app usa **solo Auth0** (`LOCAL_LOGIN_ENABLED=false`). Valida JWT en backend (JWKS), vincula email verificado a usuario local + membresía + roles. |
| **Cuenta actual** | Tenant del desarrollador (`tu-tenant.us.auth0.com`). Aplicación tipo **SPA** (Next.js). |
| **Plan / Costo aprox.** | Plan **Free** (hasta 7,000 MAU, 1 tenant, social login básico). |
| **Credencial que necesita** | En **Modal secret `chullpi-env`**: `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`.<br>En **Vercel (frontend)**: `NEXT_PUBLIC_AUTH0_DOMAIN`, `NEXT_PUBLIC_AUTH0_CLIENT_ID`, `NEXT_PUBLIC_AUTH0_AUDIENCE` (opcional).<br>**Configuración en Auth0 Dashboard:**<br>- Allowed Callback URLs: `https://TU-FRONTEND.vercel.app/auth0-callback`<br>- Allowed Logout URLs: `https://TU-FRONTEND.vercel.app`<br>- Allowed Web Origins: `https://TU-FRONTEND.vercel.app`<br>- Application Type: Single Page Application<br>- Token Endpoint Authentication Method: None (PKCE) |

---

## 5. GitHub (Repositorio + CI/CD trigger)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Host del código (monorepo). Dos remotes:<br>- `origin` = `enriquedlg005dev-ops/tax-con-fe` (conectado a Vercel: push a `master` → redeploy frontend)<br>- `empresa` = `Superinkaweb2/TaxConFe2026DEV` (rama `main`, copia para gerente) |
| **Cuenta actual** | Dos cuentas/organizaciones separadas. |
| **Plan / Costo aprox.** | **Gratuito** (repos privados ilimitados, Actions minutos incluidos). |
| **Credencial que necesita** | SSH key o PAT (Personal Access Token) con scopes `repo`, `workflow` para pushes. Script `backend/scripts/subir_todo.bat` hace `git push origin master && git push empresa master:main`. |

---

## 6. Ollama (Local / Embeddings para ingesta)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | En local: sirve LLM (`qwen3:4b-instruct-2507-q4_K_M`) y embeddings (`nomic-embed-text` 768 dims) para desarrollo y para el script `ingestar_neon.bat` (genera embeddings del corpus en la PC y escribe en Neon). En Modal: corre dentro de la clase `Llm` (GPU T4). |
| **Cuenta actual** | Instalado localmente en la PC del desarrollador y en la imagen Modal (`modal_app.py` lo bakea en build). |
| **Plan / Costo aprox.** | **Gratuito** (open source, Apache 2.0). Costos solo de hardware (GPU local / Modal T4). |
| **Credencial que necesita** | Ninguna (corre local). En Modal usa la imagen bakeada. Variable `OLLAMA_URL` (local) o `LLM_PROVIDER=modal` (cloud). |

---

## 7. MinIO / S3 compatible (Almacenamiento de archivos)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Guarda archivos originales de cargas (RCE, RVIE, Contanet, Excel). La BD solo guarda referencia + `sha256`. En local: MinIO (docker-compose). En demo cloud: **no usado** (sin worker, cargas no funcionan). En producción: bucket S3 compatible. |
| **Cuenta actual** | Local: MinIO en docker-compose (`http://localhost:9000`, access/secret `chullpi`/`chullpi123`). |
| **Plan / Costo aprox.** | Local: gratuito. Producción: S3 / R2 / compatible (~$0.023/GB/mes + requests). |
| **Credencial que necesita** | `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`. En `.env` local y Modal secret si se usa en cloud. |

---

## 8. Redis (Colas ARQ - solo local / producción)

| Campo | Detalle |
|-------|---------|
| **Para qué sirve** | Colas para workers ARQ: `import` (cargas), `engine` (cruces + PDT), `rag` (ingesta corpus). **No está en la demo cloud** (Modal no incluye Redis). |
| **Cuenta actual** | Local: Redis en docker-compose (`redis://localhost:6379/0`). |
| **Plan / Costo aprox.** | Local: gratuito. Producción: Redis Cloud / ElastiCache / Upstash (~$0-50/mes según uso). |
| **Credencial que necesita** | `REDIS_URL` (ej. `redis://localhost:6379/0` o `rediss://user:pass@host:port/1` con TLS). Solo en `.env` local / producción, **no en demo Modal**. |

---

## Resumen de credenciales por servicio

| Servicio | Dónde se guardan los secretos | Qué variables |
|----------|------------------------------|---------------|
| **Modal (API + GPU)** | Modal Dashboard → Secrets → `chullpi-env` | `DATABASE_URL_*`, `JWT_SECRET`, `CORS_ORIGINS`, `AUTH0_*`, `LLM_*`, `EMBED_*`, `WEB_*`, `SUPERADMIN_EMAILS`, `STORAGE_*` |
| **Vercel (Frontend)** | Vercel Dashboard → Project → Settings → Environment Variables | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_AUTH0_DOMAIN`, `NEXT_PUBLIC_AUTH0_CLIENT_ID`, `NEXT_PUBLIC_AUTH0_AUDIENCE` |
| **Neon (BD)** | Modal secret `chullpi-env` (3 URLs) + `.env` local | `DATABASE_URL_OWNER`, `DATABASE_URL_APP`, `DATABASE_URL_RAG` |
| **Auth0** | Modal secret + Vercel env vars | `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID` (backend); `NEXT_PUBLIC_AUTH0_*` (frontend) |
| **GitHub** | SSH key / PAT en máquina del desarrollador | Para `git push` (script `subir_todo.bat`) |
| **MinIO / S3** | `.env` local / Modal secret (producción) | `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` |
| **Redis** | `.env` local / producción (no en demo) | `REDIS_URL` |

> **Regla de oro:** Las credenciales reales **nunca** van en el repositorio. Se entregan por **canal privado** (gestor de contraseñas, mensaje cifrado, reunión). Los archivos `.env.example`, `.env.modal.example`, `frontend/.env.example` solo tienen **nombres y valores de ejemplo**.