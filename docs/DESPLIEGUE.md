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
