# Despliegue demo (Vercel + Modal + Neon + Auth0)

Guía para la demo gratuita/mínimo costo de **Tax con Fe**. Usa solo datos ficticios.

## Arquitectura (demo)
- **Frontend:** Vercel (Next.js). Se redespliega al hacer `git push` a GitHub.
- **API:** Modal (`app=tax-con-fe`, función web `api`). CPU pequeña, scale-to-zero.
- **LLM/embeddings:** Modal clase `Llm` (GPU T4) con Ollama + `qwen3:4b-instruct-2507-q4_K_M` + `nomic-embed-text` (768 dims). Scale-to-zero. **Sin endpoint web público**: solo se invoca internamente desde la API por `.remote()` (autenticación de Modal).
- **BD:** Neon PostgreSQL (+pgvector). Migraciones ya aplicadas; corpus se ingesta aparte.
- **Auth:** Auth0 (login normal). `LOCAL_LOGIN_ENABLED=false`.

### Limitaciones de esta demo
- **Sin Redis ni worker ARQ.** Cargas de archivos y cruces **NO funcionan** en la demo cloud.
- **Solo asistente RAG / consulta** (y pantallas que no dependan de worker).
- Al abrir el asistente se calientan los modelos en la GPU. La primera vez puede tardar unos 3 minutos (normal en scale-to-zero); la UI avisa y reintenta sola si la consulta agota el tiempo.
- Usa solo datos ficticios. No subir datos reales.

## Costos y cómo apagar todo (mínimo gasto)
- **Modal:** escala a cero cuando no hay tráfico (`scaledown_window` corto). No dejes llamadas automáticas. Para apagar por completo: elimina el app/secret en Modal o no lo despliegues.
- **Neon:** plan gratuito; puede suspenderse por inactividad.
- **Vercel:** plan hobby; redespliega solo con push.
- **Auth0:** plan gratuito.
- **Recomendación:** no ejecutes `modal deploy` repetidamente; no hagas pruebas en bucle; apaga/borra el despliegue Modal si no se usa.

## 0) Dos repositorios (remotes)
El proyecto se publica en dos remotes de GitHub:
- **origin** = cuenta del desarrollador (`enriquedlg005dev-ops/tax-con-fe`), conectado a **Vercel**: cada push a `master` redespliega el frontend.
- **empresa** = repositorio del gerente (`Superinkaweb2/TaxConFe2026DEV`), copia del proyecto en la rama `main`.

Comandos de actualización (desde la raíz del repo):
```bat
git push origin master
git push empresa master:main
```
O bien, en un solo paso con pausa final: `backend\scripts\subir_todo.bat`.

**Modal, Neon y Auth0 no dependen del repositorio.** Un `git push` no actualiza la API de Modal, ni la base de datos de Neon, ni la configuración de Auth0: Modal se despliega manualmente (`modal deploy`), Neon conserva sus datos y Auth0 su configuración.

## 1) Variables por servicio

### A. Modal secret `chullpi-env` (API + migrar + clase Llm)
Crear/actualizar en Modal (Dashboard → Secrets → `chullpi-env`) con **estos nombres**:

| Variable | Valor (ejemplo / instrucción) |
|---|---|
| `DATABASE_URL_OWNER` | `postgresql+asyncpg://OWNER:PASSWORD@HOST/neondb?ssl=require` (rol dueño Neon, para migraciones) |
| `DATABASE_URL_APP` | `postgresql+asyncpg://chullpi_app:PASSWORD@HOST/neondb?ssl=require` (rol app sin BYPASSRLS) |
| `DATABASE_URL_RAG` | `postgresql+asyncpg://chullpi_rag:PASSWORD@HOST/neondb?ssl=require` (solo lectura RAG) |
| `ENV` | `production` |
| `DEBUG` | `false` |
| `JWT_SECRET` | secreto largo aleatorio |
| `CORS_ORIGINS` | `https://TU-FRONTEND.vercel.app` (sin barra final; coma si hay varios) |
| `LOCAL_LOGIN_ENABLED` | `false` |
| `AUTH0_DOMAIN` | `tu-tenant.us.auth0.com` |
| `AUTH0_CLIENT_ID` | Client ID de la app Auth0 |
| `SUPERADMIN_EMAILS` | tu correo admin (coma si varios) |
| `LLM_PROVIDER` | `modal` |
| `LLM_MODEL` | `qwen3:4b-instruct-2507-q4_K_M` |
| `EMBED_PROVIDER` | `modal` |
| `EMBED_MODEL` | `nomic-embed-text` |
| `LLM_TIMEOUT_SECONDS` | `120` |
| `LLM_THINK` | `false` |
| `LLM_NUM_CTX` | `8192` |
| `RAG_INCLUIR_PRUEBA` | `true` |
| `WEB_RETRIEVAL_ENABLED` | `true` (consulta web oficial en todas las preguntas) |
| `WEB_SEARCH_PROVIDER` | `auto` (gob.pe primero; Bing solo como último respaldo) |
| `WEB_SEARCH_API_KEY` | vacío; solo se usa Brave como respaldo si configuras una key |
| `WEB_MAX_PAGES` | `3` |
| `SITIOS_PERMITIDOS_PATH` | `/root/corpus/sitios_permitidos.yaml` |
| `STORAGE_BACKEND` | `local` |
| `STORAGE_LOCAL_DIR` | `/tmp/uploads` |

> No incluyas `REDIS_URL` en la demo (no hay worker). No pongas secretos en el repo.

### A.2 Escalado de Modal (GPU apagada cuando no hay consultas)

Estos valores **no** son secretos: son parámetros de despliegue que Modal aplica
al desplegar. Se pueden fijar con variables de entorno **en la sesión que
ejecuta `modal deploy`** (los secretos de Modal son de solo escritura para el
cliente, así que no se pueden leer en tiempo de despliegue). Si no se exportan,
`modal_app.py` usa los valores por defecto, que son los actuales:

| Variable de despliegue | Por defecto | Qué hace |
|---|---|---|
| `MODAL_API_SCALEDOWN_WINDOW` | `60` | Segundos que la API (CPU) sigue viva tras la última petición. |
| `MODAL_LLM_SCALEDOWN_WINDOW` | `300` | Segundos que la GPU T4 sigue viva tras la última consulta (5 min). |
| `MODAL_LLM_MIN_CONTAINERS` | `0` | Contenedores GPU **always-on**. `0` = la GPU **se apaga** cuando no hay consultas (scale-to-zero). |
| `MODAL_API_MAX_CONTAINERS` | `1` | Máx. contenedores API simultáneos. |
| `MODAL_LLM_MAX_CONTAINERS` | `1` | Máx. contenedores GPU simultáneos (con `1`, las consultas concurrentes se serializan en Ollama). |

> **No pongas `MODAL_LLM_MIN_CONTAINERS=1` si no quieres pagar la GPU 24/7.**
> Con `0` (por defecto) la GPU solo se enciende al llegar una consulta y se
> apaga pasado `scaledown_window`. `OLLAMA_NUM_PARALLEL` (secret, por defecto
> `1`) define cuántas consultas simultáneas atiende Ollama por contenedor.

Ejemplo (PowerShell, desde la raíz del repo):
```powershell
$env:PYTHONIOENCODING="utf-8"
$env:MODAL_LLM_SCALEDOWN_WINDOW="300"   # igual que el valor actual
$env:MODAL_LLM_MIN_CONTAINERS="0"       # GPU apagada sin consultas
backend/.venv/Scripts/modal.exe deploy modal_app.py > deploy_out.txt 2>&1
```

Precios de referencia (solo información, no se aplican aquí):
T4 `0.000150 USD/s` = **0.54 USD/h**; CPU `0.0000131 USD/núcleo/s` =
**0.047 USD/h por núcleo**; memoria `0.00000222 USD/GiB/s` = 0.008 USD/GiB·h.
Fuente: <https://modal.com/pricing>.

### B. Vercel (Frontend, Project → Settings → Environment Variables)
| Variable | Valor |
|---|---|
| `NEXT_PUBLIC_API_URL` | URL pública de Modal de la función `api` (sin barra final) |
| `NEXT_PUBLIC_AUTH0_DOMAIN` | `tu-tenant.us.auth0.com` |
| `NEXT_PUBLIC_AUTH0_CLIENT_ID` | Client ID Auth0 |
| `NEXT_PUBLIC_AUTH0_AUDIENCE` | (si aplica; vacío si no se usa) |

`NEXT_PUBLIC_*` se incrusta en build: si cambia, redeploy.

### C. Neon
- BD PostgreSQL con extensiones usadas por migraciones (`vector`, `pg_trgm`, etc.).
- Roles `chullpi_app` y `chullpi_rag` creados por migraciones/seed según el proyecto.
- Migraciones aplicadas. `fuente_normativa` puede estar vacía hasta ejecutar ingesta.

## 2) Desplegar API en Modal (manual, con cuidado)
> No ejecutar automáticamente desde agentes. Requiere Modal CLI autenticado.

En PowerShell (desde la raíz del repo):
```powershell
$env:PYTHONIOENCODING="utf-8"
backend/.venv/Scripts/modal.exe deploy modal_app.py > deploy_out.txt 2>&1
# Espera ~60 segundos antes del siguiente comando Modal
```
Luego (solo si necesitas aplicar migraciones/seed/superadmin):
```powershell
$env:PYTHONIOENCODING="utf-8"
backend/.venv/Scripts/modal.exe run modal_app.py::migrar > migrar_out.txt 2>&1
```
Revisa `deploy_out.txt` / `migrar_out.txt` para ver la URL y el resultado.

**Nombres que NO deben cambiar** (para conservar URL/estructura): app `tax-con-fe`, función web `api`.

## 3) Ingestar corpus oficial a Neon (desde tu PC)
Esto se hace en tu PC (usa Ollama local para embeddings) y escribe en Neon.

1. Abre Docker/servicios locales **no necesarios** (no hace falta). Solo necesitas **Ollama** corriendo.
2. Asegura el modelo: `ollama pull nomic-embed-text`.
3. Ejecuta:
   ```bat
   backend\scripts\ingestar_neon.bat
   ```
4. Pega la `DATABASE_URL_OWNER` de Neon cuando la pida (no se muestra en pantalla).
5. El script verifica Ollama/modelo, muestra `alembic current`, pide confirmación `SI`, ejecuta ingesta y muestra conteos.
6. Confirma que `fuente_chunk` > 0.

**Nota:** el script fuerza `EMBED_PROVIDER=ollama`, `EMBED_MODEL=nomic-embed-text`, `ENV=production`. No guarda la URL en disco.

## 4) Frontend en Vercel
1. Importar repo en Vercel.
2. Root Directory: `frontend`.
3. Configurar variables de entorno (sección 1B).
4. Deploy. Cada `git push` redespliega.

## 5) Auth0
- Configura la app SPA/Next.js en Auth0 con los callbacks/URLs de Vercel.
- El correo del usuario debe existir como usuario local/superadmin permitido por el backend (según reglas del proyecto).
- `SUPERADMIN_EMAILS` en Modal controla el bootstrap de superadmin por `migrar`/script.

## 6) Pruebas manuales (navegador)
1. Abre la URL de Vercel.
2. Inicia sesión con Auth0.
3. Entra a una empresa y abre **Asistente**.
4. Espera unos segundos (primer arranque en frío de GPU puede tardar).
5. Haz una pregunta del corpus. Debe responder con citas o abstención controlada.
6. Si la respuesta incluye fuente web, debe verse la etiqueta **«Fuente web · no verificada»**.
7. Verifica que **cargas/cruces** muestran limitación (demo sin worker).

## Cómo agregar documentos al corpus
1. Coloca PDF/TXT/MD en `corpus/oficial/` con su `.meta.yaml`.
2. Completa metadatos reales (nivel/tipo/título/fuentes). **No pongas `verificado: true`** salvo flujo humano de confirmación.
3. Verifica con revisión humana y confirma con:
   - `backend\scripts\confirmar_corpus.py` (o el flujo indicado por el proyecto)
4. Reingesta a Neon con `backend\scripts\ingestar_neon.bat` (usa `--reiniciar-oficial`; pedirá confirmación `SI`).

## Solución de problemas
- **CORS en navegador:** revisa `CORS_ORIGINS` en Modal (URL exacta de Vercel, sin `/` final) y redeploy.
- **401/403 Auth0:** revisa dominio/client/audience y que el usuario exista/esté permitido.
- **Asistente tarda mucho la primera vez:** arranque en frío de GPU T4 (normal). Prueba de nuevo.
- **Timeout del LLM:** revisa `LLM_TIMEOUT_SECONDS`, carga Modal, y logs de Modal.
- **"No hay evidencia"/respuesta vacía:** corpus no ingestado en Neon o embeddings inconsistentes. Revisa conteos con ingesta.
- **Cargas/cruces no funcionan:** esperado en demo (sin Redis/worker).
- **Error de conexión BD:** revisa `DATABASE_URL_*` y `?ssl=require` en Neon.
- **Modal CLI en Windows:** usa `$env:PYTHONIOENCODING="utf-8"`, redirige salida a archivo, espera 60s entre comandos.

---

## 7) Traspaso a las cuentas de la empresa (recrear todo en cuentas nuevas)

> **Objetivo:** Que el gerente tenga todo en **sus propias cuentas** (GitHub, Neon, Modal, Auth0, Vercel), sin depender de las cuentas del desarrollador.
>
> **Principio clave:** Este proyecto es un **monorepo único** con:
> - **Backend:** Python 3.11+ / FastAPI / SQLAlchemy async / Alembic / ARQ / pytest
> - **Frontend:** Next.js 16 (App Router) / React 19 / Tailwind 4 / TypeScript
>
> **Las credenciales se entregan por canal privado (gestor de contraseñas, mensaje cifrado, reunión presencial). NUNCA en el repositorio, NUNCA en issues, NUNCA en chats.**

### Orden recomendado (dependencias entre servicios)

```
1. GitHub (repo)          ← base: todo lo demás clona/importa de aquí
2. Neon (BD)              ← Modal y scripts de ingesta necesitan BD lista
3. Modal (API + GPU)      ← Vercel necesita URL de la API; Auth0 necesita callback de Vercel
4. Auth0 (Login)          ← Vercel y Modal necesitan credenciales Auth0
5. Vercel (Frontend)      ← última: importa repo, configura env vars, deploy
```

---

### 1. GitHub — Repositorio `main` en la organización de la empresa

| Paso | Acción |
|------|--------|
| 1.1 | Crear organización o cuenta personal en GitHub para la empresa (ej. `Superinkaweb2`). |
| 1.2 | Crear repo **vacío** llamado `TaxConFe2026DEV` (o el nombre que elijan). **No** inicializar con README/license/.gitignore. |
| 1.3 | En la PC del desarrollador, agregar remote `empresa` apuntando al nuevo repo:<br>`git remote add empresa https://github.com/Superinkaweb2/TaxConFe2026DEV.git` |
| 1.4 | Pushear la rama `main` desde el repo actual:<br>`git push empresa master:main` (o usar `backend\scripts\subir_todo.bat` que ya hace esto). |
| 1.5 | **Verificar:** Entrar a GitHub → repo `TaxConFe2026DEV` → rama `main` → ver código completo. |
| 1.6 | (Opcional) Configurar branch protection en `main`: requerir PR, checks, etc. |

> **Nota:** El repo del desarrollador (`origin` = `enriquedlg005dev-ops/tax-con-fe`) sigue existiendo y conectado a Vercel. El repo de la empresa es una **copia independiente**; los dos remotes conviven. `subir_todo.bat` actualiza ambos.

---

### 2. Neon — Proyecto PostgreSQL nuevo

| Paso | Acción |
|------|--------|
| 2.1 | Crear cuenta en [neon.tech](https://neon.tech) con email de la empresa. |
| 2.2 | Crear **Proyecto nuevo** (nombre sugerido: `tax-con-fe-prod`). Región cercana (ej. `aws-us-east-1`). |
| 2.3 | En el proyecto, ir a **Branches** → `main` → **Connection details** → copiar **Host** (ej. `ep-xxx.us-east-1.aws.neon.tech`). |
| 2.4 | Crear **3 roles** (usuario/contraseña) en Neon Dashboard → **Roles**:<br>• `chullpi_owner` (dueño, para migraciones)<br>• `chullpi_app` (app, sin BYPASSRLS)<br>• `chullpi_rag` (RAG, solo lectura + INSERT auditoría)<br>**Importante:** Las migraciones (`alembic`) crean los roles y políticas RLS automáticamente si se usa `DATABASE_URL_OWNER` del dueño. |
| 2.5 | Construir las 3 cadenas de conexión (formato SQLAlchemy async):<br>`postgresql+asyncpg://USER:PASSWORD@HOST/neondb?ssl=require`<br>• `DATABASE_URL_OWNER` → usuario `chullpi_owner`<br>• `DATABASE_URL_APP` → usuario `chullpi_app`<br>• `DATABASE_URL_RAG` → usuario `chullpi_rag` |
| 2.6 | **Verificar conectividad local:** En PC con `.env` temporal, `alembic current` debe conectar sin error. |
| 2.7 | **Aplicar migraciones:** Desde la PC (usa `DATABASE_URL_OWNER` de Neon):<br>`backend\scripts\ingestar_neon.bat` → el script pide la URL, hace `alembic upgrade head`, seed, y ingesta corpus.<br>O manual:<br>`$env:DATABASE_URL_OWNER="postgresql+asyncpg://chullpi_owner:...@HOST/neondb?ssl=require"`<br>`alembic upgrade head`<br>`python scripts/seed.py` |
| 2.8 | **Verificar:** En Neon Dashboard → **Tables** → ver `empresa`, `usuario`, `fuente_normativa`, `fuente_chunk`, etc. `fuente_chunk` debe tener filas (> 0). |

---

### 3. Modal — Cuenta, secret y deploy

| Paso | Acción |
|------|--------|
| 3.1 | Crear cuenta en [modal.com](https://modal.com) con email de la empresa. |
| 3.2 | Instalar Modal CLI y autenticar:<br>`pip install modal`<br>`modal token new` (abre browser, autoriza). |
| 3.3 | En Modal Dashboard → **Secrets** → **Create Secret** → Nombre: `chullpi-env`.<br>**Copiar TODAS las variables de la tabla §1A de este doc** (valores reales de la empresa, no los ejemplos).<br>**Mínimo obligatorio:** `DATABASE_URL_OWNER`, `DATABASE_URL_APP`, `DATABASE_URL_RAG`, `JWT_SECRET`, `CORS_ORIGINS` (URL Vercel), `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID`, `SUPERADMIN_EMAILS`, `LLM_PROVIDER=modal`, `LLM_MODEL`, `EMBED_PROVIDER=modal`, `EMBED_MODEL`, `LLM_NUM_CTX=8192`, `WEB_RETRIEVAL_ENABLED=true`, `SITIOS_PERMITIDOS_PATH=/root/corpus/sitios_permitidos.yaml`. |
| 3.4 | Desde la raíz del repo (PC del desarrollador o CI):<br>`$env:PYTHONIOENCODING="utf-8"`<br>`backend/.venv/Scripts/modal.exe deploy modal_app.py > deploy_out.txt 2>&1`<br>**Esperar ~60 segundos.** |
| 3.5 | Revisar `deploy_out.txt`: debe mostrar `Created web function: api` y la **URL pública** (ej. `https://tax-con-fe--api.modal.run`). |
| 3.6 | **Si hay migraciones nuevas** (o primera vez):<br>`backend/.venv/Scripts/modal.exe run modal_app.py::migrar > migrar_out.txt 2>&1`<br>Revisar `migrar_out.txt`: debe terminar sin error y mostrar seed + superadmin creados. |
| 3.7 | **Verificar:** Abrir `https://TU-API.modal.run/health` → `{"ok": true}`. Abrir `https://TU-API.modal.run/docs` → Swagger UI. |

> **Nombres fijos (NO cambiar):** App `tax-con-fe`, función web `api`, clase `Llm`. Cambiarlos rompe la URL y el frontend.

---

### 4. Auth0 — Aplicación SPA para la empresa

| Paso | Acción |
|------|--------|
| 4.1 | Crear cuenta/tenant en [auth0.com](https://auth0.com) con email de la empresa (ej. `empresa.us.auth0.com`). |
| 4.2 | **Applications → Create Application** → Nombre: `Tax con Fe` → Tipo: **Single Page Application**. |
| 4.3 | **Settings → Basic Information** → copiar **Domain** y **Client ID**. |
| 4.4 | **Settings → Application URIs** (usar URL real de Vercel del paso 5):<br>• Allowed Callback URLs: `https://TU-FRONTEND.vercel.app/auth0-callback`<br>• Allowed Logout URLs: `https://TU-FRONTEND.vercel.app`<br>• Allowed Web Origins: `https://TU-FRONTEND.vercel.app` |
| 4.5 | **Settings → Advanced Settings → OAuth** → **Token Endpoint Authentication Method**: `None` (PKCE para SPA). |
| 4.6 | **Conceder acceso a usuarios:** En **User Management → Users**, crear/importar usuarios de la empresa. El backend valida que el email exista en usuario local + membresía (ver `SUPERADMIN_EMAILS` en Modal). |
| 4.7 | **Verificar:** En Modal secret `chullpi-env`, actualizar `AUTH0_DOMAIN` y `AUTH0_CLIENT_ID` con los valores nuevos. Redeploy Modal (paso 3.4). |

---

### 5. Vercel — Frontend Next.js

| Paso | Acción |
|------|--------|
| 5.1 | Crear cuenta en [vercel.com](https://vercel.com) con email de la empresa (o usar cuenta existente). |
| 5.2 | **Add New Project → Import Git Repository** → Seleccionar repo `Superinkaweb2/TaxConFe2026DEV` (rama `main`). |
| 5.3 | **Configure Project:**<br>• Framework Preset: **Next.js** (auto-detecta)<br>• Root Directory: **`frontend`**<br>• Build Command: `npm run build` (default)<br>• Output Directory: `.next` (default) |
| 5.4 | **Environment Variables** (Project → Settings → Environment Variables):<br>• `NEXT_PUBLIC_API_URL` = URL de Modal API del paso 3.5 (ej. `https://tax-con-fe--api.modal.run`) **sin barra final**<br>• `NEXT_PUBLIC_AUTH0_DOMAIN` = Domain de Auth0 del paso 4.3 (ej. `empresa.us.auth0.com`)<br>• `NEXT_PUBLIC_AUTH0_CLIENT_ID` = Client ID de Auth0 del paso 4.3<br>• `NEXT_PUBLIC_AUTH0_AUDIENCE` = (opcional, vacío si no se usa) |
| 5.5 | **Deploy**. Esperar a que termine el build. |
| 5.6 | **Verificar:** Abrir URL de Vercel (ej. `https://tax-con-fe.vercel.app`).<br>• Debe redirigir a `/login` → botón "Iniciar sesión con Auth0".<br>• Login → `/empresas` → ver lista (9 empresas semilla).<br>• Entrar a una → `/asistente` → esperar calentamiento GPU → preguntar "¿Qué es el IGV?" → respuesta con citas `[F1]`. |
| 5.7 | **Actualizar Auth0 y Modal con la URL final de Vercel:**<br>• Auth0 → Allowed Callback/Logout/Origins → poner URL real de Vercel.<br>• Modal secret `chullpi-env` → `CORS_ORIGINS` = URL real de Vercel.<br>• Redeploy Modal (paso 3.4). |

---

### 6. Comprobación final end-to-end

| Check | Cómo verificar |
|-------|----------------|
| **Frontend carga** | Abre `https://TU-FRONTEND.vercel.app` → ve login Auth0. |
| **Login funciona** | Inicia sesión con usuario de Auth0 → llega a `/empresas` → ve 9 empresas. |
| **API responde** | En Swagger (`https://TU-API.modal.run/docs`) → `GET /health` → `{"ok": true}`. |
| **Asistente responde** | En `/empresas/1/asistente` → pregunta "¿Cómo funciona el régimen de retenciones del IGV?" → respuesta con citas `[F1]`, etiqueta "Fuente web · no verificada" si aplica. |
| **CORS OK** | En DevTools → Network → request a `/chat` → status 200, sin error CORS. |
| **Cargas/cruces limitadas** | En `/empresas/1/cargas` → debe verse mensaje "Demo sin worker: cargas no disponibles". |
| **Push redeploya** | `git push origin master` → Vercel redeploya frontend automáticamente. |

---

### Entrega de credenciales al gerente

| Qué entregar | Cómo |
|--------------|------|
| `DATABASE_URL_OWNER`, `DATABASE_URL_APP`, `DATABASE_URL_RAG` | Canal privado (Bitwarden, 1Password, señal, reunión) |
| `JWT_SECRET` (string aleatorio largo) | Canal privado |
| `AUTH0_DOMAIN`, `AUTH0_CLIENT_ID` | Canal privado |
| `SUPERADMIN_EMAILS` (correos admin de la empresa) | Canal privado |
| Modal token / acceso a cuenta | Invitación a la organización Modal o credenciales |
| Neon acceso a proyecto | Invitación a la organización Neon o credenciales |
| Auth0 acceso a tenant | Invitación a la organización Auth0 o credenciales |
| Vercel acceso a proyecto | Invitación a la organización Vercel o credenciales |
| GitHub acceso a repo `TaxConFe2026DEV` | Invitación a la organización GitHub |

> **NUNCA** escribir nada de lo anterior en `.env`, `.env.modal`, issues, PRs, chats, emails sin cifrar, ni en el repositorio.
