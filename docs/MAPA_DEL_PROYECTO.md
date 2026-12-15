# Mapa del Proyecto — Tax con Fe (chullpi)

Guía para entender **qué hace cada carpeta y archivo importante** sin entrar en el código línea por línea. Pensado para que una persona no técnica pueda orientarse y para mostrar el código a stakeholders.

---

## Estructura general (monorepo)

```
PROYECTO_IA/
├── backend/          # API Python (FastAPI) + workers + motor de reglas + RAG
├── frontend/         # Web Next.js (React) + Tailwind
├── corpus/           # Fuentes normativas (oficiales + prueba) con metadatos
├── docs/             # Documentación técnica y de despliegue
├── scripts/          # Scripts de utilidad (seed, ingesta, superadmin, despliegue)
├── modal_app.py      # Despliegue Modal (API CPU + clase Llm GPU)
├── docker-compose.yml # Servicios locales (Postgres, Redis, MinIO)
└── AGENTS.md         # Reglas para agentes de desarrollo
```

---

## Backend — `backend/app/`

### `core/` — Configuración, base de datos, seguridad
| Archivo | Qué hace |
|---------|----------|
| `config.py` | Lee variables de entorno (`.env`) con Pydantic Settings. Define `settings` usado en toda la app. |
| `db.py` | Crea engines SQLAlchemy async para los 3 roles: owner (migraciones), app (RLS), rag (solo lectura). |
| `security.py` | JWT, hash de contraseñas, MFA (TOTP), dependencias de autenticación. |
| `auth0.py` | Validación de tokens Auth0 (JWKS, claims, roles). |
| `rbac.py` | Roles (`admin`, `especialista`, `revisor`, `cliente`) y decoradores/dependencias por permiso. |

### `api/` — Endpoints HTTP (FastAPI)
| Archivo | Qué expone |
|---------|------------|
| `main.py` | App FastAPI, lifespan, CORS, healthcheck, incluye routers. |
| `auth.py` | `POST /auth/login` (JWT local), `GET /auth/me`, MFA. |
| `empresas.py` | CRUD empresas, lista mis empresas (respeta RLS). |
| `cargas.py` | `POST /cargas` sube archivo → encola worker import; `GET /cargas/{id}` progreso SSE. |
| `alertas.py` | Listado alertas con filtros, detalle, cambio de estado (roja/ámbar/verde). |
| `calculos.py` | `POST /calculos` ejecuta PDT 621/617; casillas con traza. |
| `rag.py` | `POST /empresas/{id}/chat` asistente RAG; `POST /asistente/calentar` warmup GPU. |
| `usuarios.py` | Gestión de usuarios y membresías (solo admin/superadmin). |
| `superadmin.py` | Panel superadmin: crear admins, ver todo, auditoría. |

### `ingestion/` — Carga y normalización de archivos (Nivel 1, sin IA)
| Archivo/Carpeta | Qué hace |
|-----------------|----------|
| `parsers/` | Parsers para formatos SUNAT: `rce.py` (RCE TXT), `rvie.py` (RVIE TXT), `contanet.py` (Excel). |
| `normalize.py` | Normaliza filas crudas al esquema `comprobante` (tipos, decimales, fechas, RUC). |
| `copy_writer.py` | Inserción masiva con `COPY` (rápido, idempotente por `sha256`). |
| `schemas.py` | Modelos Pydantic de validación de entrada. |
| `layouts/` | Definición de columnas por formato (orden, tipos, obligatorios). |

### `engine/` — Motor de reglas y cálculo PDT (Nivel 1, sin IA)
| Archivo/Carpeta | Qué hace |
|-----------------|----------|
| `registry.py` | Registro de reglas por código + versión; busca la versión vigente para una fecha. |
| `rules/` | Reglas unitarias: cruce ERP vs SIRE, RUC padrón, duplicados, fechas, IGV, totales. |
| `pdt621/` | Cálculo PDT 621 (casillas ventas, compras, crédito fiscal, IGV por pagar, saldo a favor). |
| `pdt617/` | Cálculo PDT 617 (retenciones no domiciliados, prorrata, orden imputación créditos). |
| `runner.py` | Orquesta: carga → cruces → alertas → cálculo 621 → cálculo 617 → bitácora. |

### `alerts/` — Alertas y bitácora
| Archivo | Qué hace |
|---------|----------|
| `service.py` | Crea alertas (roja/ámbar/verde), escribe en bitácora (solo INSERT), transiciones de estado. |
| `models.py` | Esquemas de alerta, bitácora, severidad. |

### `rag/` — Asistente con IA (Nivel 2, solo lectura)
| Archivo | Qué hace (1-2 frases) |
|---------|------------------------|
| `service.py` | **Orquestador principal**: normaliza la pregunta, resuelve enlaces/cronogramas directos sin LLM, recupera corpus+web en paralelo, arma prompt, llama al LLM, valida citas, reintenta o cae a extractivo. |
| `retrieve.py` | Búsqueda híbrida (vectorial pgvector + léxica pg_trgm) en `fuente_chunk`; fusiona scores y filtra por vigencia/nivel. |
| `web.py` | Crawl web efímero acotado a dominios oficiales (`sunat.gob.pe`, `gob.pe`, `mef.gob.pe`); resuelve enlaces directos y cronogramas vigentes **sin LLM**; extrae tablas de vencimientos. |
| `discover.py` | Descubre secciones dentro de los dominios oficiales leyendo menús reales; cachea índice de secciones. |
| `cronograma.py` | Parsea tablas de cronograma SUNAT (HTML/TXT); calcula "este mes" = período anterior; elige tabla correcta (mensual vs atraso). |
| `normalizador.py` | Normaliza consultas en 4 capas: minúsculas/sin tildes, separa palabras pegadas, diccionario aprobado (sinónimos/typos), similitud alta; devuelve `Normalizacion` con `requiere_confirmacion` si baja confianza. |
| `limpieza.py` | **Determinista, sin IA**: elimina menús, cabeceras, pies, bloques con alta densidad de enlaves de páginas web y fragmentos de corpus antiguo ("Pasar al contenido principal", "Menu top", "Cronograma × Cerrar Cronograma..."). |
| `validate.py` | Valida respuesta del LLM: cada cita debe ser subcadena exacta del fragmento citado; rechaza alucinaciones; modo extractivo si falla validación. |
| `prompts.py` | Construye prompts system/user con instrucciones estrictas, esquema JSON de respuesta, fragmentos numerados `[F1]...`, regla "solo datos de estas fuentes". |
| `ingest.py` | Ingesta de corpus: chunking por artículo (Código Tributario) o por tamaño/solapamiento; embeddings; guarda en `fuente_normativa` + `fuente_chunk` con metadatos y `verificado`. |
| `providers/` | **Interfaces** `LLMProvider` y `EmbeddingProvider` + implementaciones: `ollama.py` (local), `modal.py` (GPU remota), `openai_compat.py` (APIs compatibles), `fake.py` (tests), `base.py` (excepciones comunes). |

### `workers/` — Workers ARQ (procesos pesados fuera del request)
| Archivo | Qué hace |
|---------|----------|
| `settings.py` | Configuración ARQ (Redis, colas `import`, `engine`, `rag`, timeouts). |
| `import_job.py` | Worker import: parsea archivo, normaliza, COPY, marca carga procesada, encola cruces. |
| `engine_job.py` | Worker engine: ejecuta cruces, genera alertas, calcula 621/617. |
| `rag_job.py` | Worker rag: ingesta corpus (embeddings), reingesta, limpieza. |
| `queue.py` | Helpers para encolar jobs y leer progreso (SSE). |

### `tests/` — Tests (pytest)
- `test_rag_*.py`: RAG (recuperación, servicio, web, normalizador, limpieza, proveedores, contexto).
- `test_engine_*.py`: Motor (cruces, PDT 621/617, runner).
- `test_ingestion_*.py`: Parsers, normalización, idempotencia.
- `test_auth*.py`: Auth, RBAC, RLS, Auth0.
- `conftest.py`: Base de pruebas aislada `chullpi_test`, fixtures de proveedores fake.

### `migrations/` — Alembic (versiones de BD)
- `versions/0001_base.py` ... `0011_rag.py`: Esquema completo (empresas, usuarios, cargas, comprobantes particionados, alertas, casillas, bitácora, fuentes RAG, índices vectoriales).
- `env.py`: Configuración async para Alembic.

### `scripts/` — Scripts de utilidad (línea de comandos)
| Script | Qué hace |
|--------|----------|
| `seed.py` | Crea 9 empresas ficticias + usuarios semilla (admin FF, especialista, revisor, cliente) con membresías. |
| `crear_superadmin.py` | Promueve usuarios a superadmin (lee `SUPERADMIN_EMAILS`). |
| `confirmar_corpus.py` | Flujo humano: revisa metadatos pendientes, pide confirmación, marca `verificado: true` (solo humano). |
| `importar_fuentes.py` | Descarga fuentes del Excel del gerente (`bateria_consultas_ff.xlsx` hoja "Fuentes"), crea metadatos sin verificar. |
| `ingestar_corpus.py` | Ingesta corpus local a BD (con `--reiniciar-oficial` borra solo oficial y reingesta). |
| `ingestar_neon.bat` | Wrapper Windows: verifica Ollama/modelo, pide `DATABASE_URL_OWNER` de Neon, ejecuta ingesta. |
| `evaluar_excel.py` | Mide recuperación real (sin LLM) contra hoja "Verificada en fuente oficial" del Excel. |
| `evaluar_respuestas.py` | Ejecuta pipeline completo sobre muestra del Excel, deja respuestas para revisión humana. |
| `subir_todo.bat` | `git push origin master && git push empresa master:main` (actualiza ambos remotes). |
| `cargar_padron.py` | Carga padrón SUNAT (RUC válidos/no habidos/SSCO) para validaciones. |
| `auditar_chunks.py`, `inventario_corpus.py`, `plantilla_meta.py`, `gen_muestras_cruce.py`, `diagnosticar_rag.py`, `demo_preparar.py`, `demo_reset.py` | Utilidades varias de diagnóstico y preparación de demo. |

---

## Frontend — `frontend/src/`

### `app/` — Next.js App Router (páginas por ruta)
| Ruta | Qué muestra |
|------|-------------|
| `/` | Landing / redirige a login o empresas. |
| `/login` | Login Auth0 (botón) + login local (si habilitado). |
| `/auth0-callback` | Callback Auth0 → intercambia código por tokens → redirige a `/empresas`. |
| `/empresas` | Lista "Mis empresas" (respeta RLS via API). |
| `/empresas/[id]` | Detalle empresa: RUC, régimen, config. |
| `/empresas/[id]/alertas` | Tablero alertas con filtros (severidad, período, estado). |
| `/empresas/[id]/asistente` | **Chat consultor**: historial, marcadores `[F1]`, etiqueta "Fuente web · no verificada", botón calentar. |
| `/empresas/[id]/cargas` | Subida archivos + progreso SSE (solo local, demo cloud sin worker). |
| `/empresas/[id]/usuarios` | Gestión membresías (solo admin). |
| `/superadmin` | Panel superadmin: usuarios, empresas, auditoría. |

### `components/` — Componentes React reutilizables
| Componente | Qué hace |
|------------|----------|
| `Auth0Shell.tsx` | Wrapper que provee `Auth0Provider` y maneja estado de autenticación. |
| `Auth0LoginButton.tsx` | Botón "Iniciar sesión con Auth0" (usa SDK `@auth0/auth0-react`). |
| `LogoutButton.tsx` | Botón cerrar sesión (Auth0 + limpia JWT local). |
| `BrandText.tsx` | Texto "Tax con Fe" con estilo consistente. |

### `lib/` — Utilidades cliente
| Archivo | Qué hace |
|---------|----------|
| `api.ts` | Cliente `fetch` tipado a la API (endpoints, tipos, manejo errores, SSE). |
| `auth.ts` | Helpers JWT local (guardar/leer/borrar token, `isAuthenticated`). |
| `auth0-config.ts` | Configuración Auth0 (domain, clientId, audience, redirectUri). |
| `asistente.ts` | Tipos y helpers del chat (mensajes, citas, marcadores, modo respuesta). |
| `marcadores.ts` | Lógica de marcadores clicables `[F1]` → abre panel lateral con fragmento. |
| `alertas.ts` | Helpers para formatear alertas (severidad, iconos, colores). |

---

## Corpus — `corpus/`

| Carpeta | Qué contiene |
|---------|--------------|
| `oficial/` | Fuentes normativas oficiales (PDF, TXT, MD) **cada una con su `.meta.yaml`** (nivel, tipo, título, número, fecha, URL, verificado). Subcarpeta `no_usar/` = descartadas. |
| `prueba/` | Corpus de prueba para desarrollo (no versionado en git real, solo fixtures). |

> **Regla:** `verificado: true` **solo** lo pone un script tras revisión humana (`confirmar_corpus.py`). El agente NUNCA lo pone.

---

## Docs — `docs/`

| Archivo | Qué contiene |
|---------|--------------|
| `DISENO.md` | Diseño técnico completo: arquitectura, BD, pipeline RAG, plan 7 días, principios. |
| `TAREAS.md` | Lista de tareas por día/fase, aceptaciones, pendientes. |
| `DESPLIEGUE.md` | Guía paso a paso demo cloud (Vercel + Modal + Neon + Auth0) + solución problemas. |
| `MAPA_DEL_PROYECTO.md` | Este archivo. |
| `AVANCE.md` | Registro de avance para gerente (commits reales agrupados por tema). |
| `SERVICIOS_EXTERNOS.md` | Servicios externos (Vercel, Modal, Neon, Auth0, GitHub), cuentas, costos, credenciales. |
| `bateria_consultas_ff.xlsx` | Excel del gerente: hoja "Fuentes" (para ingesta), hoja "Batería" (preguntas esperadas). |

---

## Archivos raíz importantes

| Archivo | Qué hace |
|---------|----------|
| `modal_app.py` | Define app Modal `tax-con-fe`: función web `api` (CPU) + clase `Llm` (GPU T4, `.remote()`, sin endpoint público). Warmup y chat leen `LLM_NUM_CTX` (defecto 8192) para evitar recarga de modelo. |
| `docker-compose.yml` | Levanta Postgres 16 + pgvector, Redis, MinIO (local). |
| `.env.example` | Variables de entorno ejemplo (backend local). |
| `.env.modal.example` | Variables para secret Modal `chullpi-env` (ejemplo, sin secretos reales). |
| `frontend/.env.example` | Variables frontend ejemplo (`NEXT_PUBLIC_*`). |
| `AGENTS.md` | Reglas obligatorias para agentes (Nivel 1 sin IA, RLS, auditoría, idempotencia, etc.). |
| `backend/scripts/subir_todo.bat` | Push a ambos remotes (origin master + empresa main). |

---

## Diagrama de texto: Recorrido de una pregunta del usuario

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ PANTALLA (Next.js)                                                          │
│ Usuario escribe: "¿Cómo funciona el régimen de retenciones del IGV?"         │
│ → POST /empresas/{id}/chat (JWT + empresa_id)                               │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ API (FastAPI - rag.py)                                                      │
│ - Valida JWT, RBAC, SET LOCAL app.empresa_ids                               │
│ - Llama a rag.service.responder(pregunta, fecha, proveedores, engine)       │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ NORMALIZAR (rag.normalizador)                                               │
│ 1. Minúsculas + sin tildes                                                  │
│ 2. Separar palabras pegadas ("stribytps" → "strip y tips")                  │
│ 3. Diccionario aprobado ("lwy" → "ley", "lonk" → "link")                    │
│ 4. Similitud alta (umbral 0.86)                                             │
│ → Normalizacion { texto, requiere_confirmacion, sugerencia, candidatas }    │
│ Si baja confianza: devuelve "Entendí tu consulta como… [sugerencia] ¿Confirmas?" │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ ¿ENLACE / CRONOGRAMA DIRECTO? (rag.web.resolver_directo_web)                │
│ - Busca en tabla de atajos (enlaces oficiales sembrados)                    │
│ - Detecta intención cronograma ("vencimientos este mes RUC terminado en 5") │
│ - Si coincide claro: RESPUESTA DIRECTA sin LLM, sin embeddings, sin GPU      │
│ - Si NO coincide: continúa flujo normal con resolución directa DESACTIVADA   │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 │
                    ┌────────────┴────────────┐
                    ▼                         ▼
        ┌───────────────────┐       ┌───────────────────┐
        │ CORPUS (retrieve) │       │ WEB (rag.web)     │
        │ - Búsqueda vector │       │ - Crawl efímero   │
        │   (pgvector HNSW) │       │   dominios officiel│
        │ - Búsqueda léxica │       │ - Limpieza        │
        │   (pg_trgm)       │       │   (limpieza.py)   │
        │ - Fusiona scores  │       │ - Máx 3 páginas   │
        │ - Filtra vigencia │       │ - 25 s timeout    │
        └─────────┬─────────┘       └─────────┬─────────┘
                  │                           │
                  └─────────────┬─────────────┘
                                ▼
        ┌─────────────────────────────────────────────┐
        │ COMBINAR RECUPERACIONES                     │
        │ (_combinar_recuperaciones)                  │
        │ - Si norma/concepto: CORPUS PRIMERO + máx 2 │
        │   web (nunca web sobre corpus que responde) │
        │ - Si temporal (fechas/plazos): WEB PRIMERO  │
        │ - Si mixto: intercalado 4 corpus + 4 web    │
        └─────────────────────┬───────────────────────┘
                              ▼
        ┌─────────────────────────────────────────────┐
        │ PRESUPUESTO DE TOKENS                       │
        │ (recortar_fragmentos_al_presupuesto)        │
        │ - Estima tokens ≈ caracteres / 3.5          │
        │ - Recorta fragmentos de menor score         │
        │ - Objetivo: < 75% de LLM_NUM_CTX (8192)     │
        └─────────────────────┬───────────────────────┘
                              ▼
        ┌─────────────────────────────────────────────┐
        │ MODELO LLM (providers: ollama / modal)      │
        │ - Prompt system + user con fragmentos [F1]  │
        │ - Schema JSON estricto (respuesta, citas)   │
        │ - think=false, temperature=0                │
        │ - Reintenta 1 vez si 400 "exceeds context"  │
        │   con la mitad de fragmentos                │
        └─────────────────────┬───────────────────────┘
                              ▼
        ┌─────────────────────────────────────────────┐
        │ VALIDAR CITAS (rag.validate)                │
        │ - Cada cita = subcadena exacta del fragmento│
        │ - Si falla: reintenta 1 vez (mismo prompt)  │
        │ - Si vuelve a fallar: MODO EXTRACTIVO       │
        │   (devuelve fragmentos literales, sin LLM)  │
        └─────────────────────┬───────────────────────┘
                              ▼
        ┌─────────────────────────────────────────────┐
        │ RESPUESTA FINAL                             │
        │ {                                           │
        │   "respuesta": "... [F1] ... [F2] ...",     │
        │   "citas": [{fragmento_id, cita_textual}],  │
        │   "modo": "redactado" | "extractivo",       │
        │   "motivo_modo": "...",                     │
        │   "fragmentos_usados": [...],               │
        │   "normalizacion": {...},                   │
        │   "conflicto": false                        │
        │ }                                           │
        └─────────────────────────────────────────────┘
```

---

## Cómo mostrar el código a alguien no técnico

**6 rutas de archivos más representativas y qué ver en cada una:**

| # | Archivo | Qué ver / mostrar |
|---|---------|-------------------|
| 1 | `backend/app/rag/service.py` | **Corazón del asistente**: función `responder()` ~50 líneas que muestra el flujo completo (normalizar → directo → recuperar → combinar → presupuesto → LLM → validar). Busca `_responder_normalizado` y `_responder_con_fragmentos`. |
| 2 | `backend/app/rag/validate.py` | **Cero alucinaciones**: función `validar_respuesta()` verifica que cada cita sea subcadena exacta del fragmento. Si falla → modo extractivo. Es la garantía de confianza. |
| 3 | `backend/app/rag/web.py` | **Web sin LLM**: `resolver_directo_web()` resuelve enlaces y cronogramas SUNAT leyendo HTML/TXT real, sin llamar al modelo. `recuperar_web()` hace crawl acotado + limpieza. |
| 4 | `backend/app/engine/runner.py` | **Motor sin IA**: `run_pipeline()` orquesta carga → cruces → alertas → PDT 621 → PDT 617. Cada paso es función pura, versionada, testeable. No hay `import rag` ni LLM. |
| 5 | `backend/app/core/config.py` | **Configuración centralizada**: todas las variables de entorno en un solo lugar (`settings.llm_num_ctx`, `settings.rag_min_similarity`, etc.). Cambiar proveedor LLM = cambiar una variable. |
| 6 | `frontend/src/app/empresas/[id]/asistente/page.tsx` | **UI del chat**: historial, burbujas con marcadores `[F1]` clicables, etiqueta "Fuente web · no verificada", indicador "calentando GPU", manejo de streaming/abstención. |

---

## Convenciones clave para orientarse

- **Nivel 1** (`engine/`, `ingestion/`) = **sin IA**. Reglas puras, alertas, cálculos. Si algo no cuadra → alerta + bitácora.
- **Nivel 2** (`rag/`) = **solo lectura**. BD con rol `chullpi_rag` (SELECT + INSERT auditoría). Respuestas = borradores para aprobación humana.
- **Multi-tenant**: toda tabla de negocio tiene `empresa_id` + RLS. API usa rol `chullpi_app` (sin BYPASSRLS). Cada request: `SET LOCAL app.empresa_ids = '...'`.
- **Auditoría**: tabla `bitacora` = solo INSERT (nunca UPDATE/DELETE). Cada carga, modificación, aprobación deja rastro.
- **Idempotencia**: cargas por `sha256`, cálculos por `hash_inputs`. Reintentar no duplica.
- **Dinero**: `numeric(18,2)` en BD, `Decimal` en Python. Nunca `float`.
- **Procesos pesados** → workers ARQ (Redis). En demo cloud **no hay Redis/worker** → cargas/cruces no funcionan.
- **LLM/Embeddings** detrás de interfaces (`LLMProvider`, `EmbeddingProvider`). Config por `.env`, sin nombres de modelo en código.
- **Secretos**: nunca en repo. `.env`, `.env.modal*` en `.gitignore`. Credenciales por canal privado.
