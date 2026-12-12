# Tareas para OpenCode

Uso: pega al agente UNA tarea a la vez, tal como está escrita. No pases a la siguiente hasta que la aceptación pase.
Plantilla de prompt: `Lee AGENTS.md. Ejecuta SOLO la tarea T1.x de docs/TAREAS.md. Usa la sección indicada de docs/DISENO.md. Al terminar, corre la aceptación y muéstrame el resultado.`

## Avisos sobre el SQL de docs/DISENO.md (correcciones obligatorias)
- Agregar `CREATE EXTENSION IF NOT EXISTS citext;` (se usa en `usuario.email`).
- `comprobante` es particionada por HASH(empresa_id): hay que crear las 16 particiones (`MODULUS 16, REMAINDER 0..15`).
- `bitacora` es particionada por rango de `ts`: crear una partición DEFAULT más particiones mensuales.
- RLS no aplica al superusuario ni al dueño de la tabla: usar `ALTER TABLE ... FORCE ROW LEVEL SECURITY` y un rol `chullpi_app` sin BYPASSRLS.

## DÍA 1 — Cimientos

**T1.1 Esqueleto del backend** (DISENO §5)
Crear `backend/` con `pyproject.toml` (dependencias de §5), carpetas `app/{core,api,ingestion,engine,alerts,rag,workers,tests}` con `__init__.py`, `app/main.py` con `GET /health`, y `app/core/config.py` (pydantic-settings leyendo `.env`).
Aceptación: `uvicorn app.main:app` arranca y `GET /health` devuelve `{"ok": true}`; `pytest` corre un test de health.

**T1.2 Base de datos y Alembic async** (§2)
Conexión asyncpg en `app/core/db.py` y Alembic configurado para usar `DATABASE_URL_OWNER`.
Aceptación: con `docker compose up -d`, `alembic current` conecta sin error.

**T1.3 Migración 0001: base** (§2.1)
Extensiones (`vector`, `pg_trgm`, `unaccent`, `citext`), enums y tablas `empresa`, `usuario`, `membresia`, `periodo`.
Aceptación: `alembic upgrade head` y `alembic downgrade -1` funcionan.

**T1.4 Migración 0002: operación** (§2.1)
`carga`, `comprobante` (16 particiones hash), `padron_sunat`, `regla`, `alerta`, `calculo_run`, `casilla_valor`, `bitacora` (partición default + mensuales), `comunicacion_borrador`.
Aceptación: upgrade/downgrade funcionan; test que inserta en `comprobante` y verifica que cae en una partición.

**T1.5 Migración 0003: RAG** (§2.2)
`fuente_normativa`, `fuente_chunk` (índices HNSW y GIN), `consulta_ia`.
Aceptación: upgrade/downgrade funcionan; `\d fuente_chunk` muestra ambos índices.

**T1.6 Rol de app y RLS** (§2.1, AGENTS regla 3)
Crear rol `chullpi_app` (sin BYPASSRLS, con permisos DML; sin UPDATE/DELETE en `bitacora`). Habilitar y FORZAR RLS con política por `app.empresa_ids` en todas las tablas con `empresa_id`.
Aceptación: test que, conectado como `chullpi_app` con `app.empresa_ids` = empresa A, NO ve filas de la empresa B, y sin la variable no ve nada.

**T1.7 Datos semilla**
Script `backend/scripts/seed.py`: 9 empresas ficticias (RUC de prueba), usuarios de ejemplo (admin FF, especialista, revisor, cliente) con membresías.
Aceptación: se ejecuta dos veces sin duplicar.

**T1.8 Autenticación y RBAC**
`POST /auth/login` (JWT), dependencia que carga las empresas del usuario y hace `SET LOCAL app.empresa_ids` por request, decoradores por rol, y campo/hook de MFA TOTP (pyotp) sin forzarlo aún.
Aceptación: tests: cliente no puede ver otra empresa; especialista no puede aprobar; revisor sí.

**T1.9 Frontend base**
`frontend/` con Next.js + Tailwind, página de login que consume `/auth/login`, y lista de "Mis empresas".
Aceptación: iniciar sesión con un usuario semilla y ver solo sus empresas.

## DÍAS 2 a 7 (resumen)
- **Día 2:** carga de archivos + worker import + parsers SIRE (RCE/RVIE) y Contanet.
- **Día 3:** reglas de cruce, validaciones contra padrón, alertas roja/ámbar/verde.
- **Día 4:** cálculo PDT 621 con traza por casilla.
- **Día 5:** PDT 617, retenciones a no domiciliados, prorrata, orden de imputación.
- **Día 6:** pipeline RAG (ingesta, recuperador híbrido, validador de citas, `/chat`).
- **Día 7:** chat en la UI, borradores con aprobación, flujo especialista→revisor, pruebas end-to-end.

Las tareas detalladas de cada día las redacta Claude (con los formatos reales de archivos y fórmulas de casillas) al llegar a ese día.

## DÍA 4 — Corpus y asistente (hoja de ruta vigente)

- **T4.9 anterior (reingesta y evaluación v2):** reemplazada por T4.9 nueva.
- **T4.9 (nueva) Importador de fuentes desde el Excel del gerente:** lee `docs/bateria_consultas_ff.xlsx` (hoja «Fuentes»), descarga solo los dominios permitidos de `corpus/sitios_permitidos.yaml` y crea metadatos sin verificar.
- **T4.10 Chunker del Código Tributario y reingesta (código listo; reingesta pendiente):** corrige el detector/chunker del Código Tributario, admite metadatos opcionales, registra fichas locales y audita en simulación el antes/después sobre `corpus/oficial`. En esta tarea NO se ingestó ni se escribió en la base: la reingesta se ejecutará como paso aparte con `ingestar_corpus.py`.
- **T4.11 Descarga de fuentes bloqueadas (403):** reintenta únicamente las fuentes sin archivo con cabeceras completas de navegador y cookies de la portada. Si persiste el 403 en un dominio permitido, usa Playwright opcional con el Edge instalado (`msedge`, headless, 60 s), reutilizando un solo navegador para guardar PDFs o extraer texto visible. Incluye tests sin red y ejecución real con informe de descargas y fallos; no ingesta ni escribe en la base.
- **T4.12 Reingesta limpia del corpus oficial:** `ingestar_corpus.py --reiniciar-oficial` pide escribir `SI`, borra solo fuentes y chunks con `es_prueba=false` conservando el corpus de prueba y `consulta_ia`, y luego ingesta la ruta indicada. Omite fuentes con `verificado: false`, muestra progreso por fuente y termina con una tabla de ingestadas, chunks por fuente, omitidas con motivo, fallidas y tiempo total. Incluye tests con la base de prueba; no ejecuta la reingesta de desarrollo.

## DÍA 5 — Recuperación y chat

- **T5.1 Recuperación y medición:** copia a `backend/app/tests/excel_gerente.yaml` las filas «Verificada en fuente oficial» de la hoja «Batería» con pregunta, respuesta esperada, enlace y la fuente ingestada que corresponda (o `sin_fuente`). `scripts/evaluar_excel.py` mide solo la recuperación real, sin LLM, e informa posición de la fuente esperada, porcentaje de aciertos y fallos. Corrige la selección para recortar por relevancia, dejando el nivel solo para ordenar la presentación y detectar conflictos; admite `vigente_desde` opcional y no marca conflicto en una abstención. Informes en `logs/evaluar_excel_antes.txt` y `logs/evaluar_excel_despues.txt`.
- **T5.2 Recuperación v2 y muestra de respuestas:** limita a un fragmento por fuente en el top final para diversificar el contexto; `scripts/evaluar_respuestas.py` ejecuta el pipeline completo sobre una muestra del Excel sin juzgar automáticamente y deja pregunta, respuesta esperada, respuesta generada, modo, citas y tiempo. Recuperación medida: 58/66 = 87.88 %.
- **T5.3 Calidad de la redacción y modelo (qwen2.5:7b, Apache 2.0, uso comercial)**
- **T5.4 Modo conversación**
- **T5.5 Diseño del chat**

## DÍA 6 — Despliegue público

- **T6.1 Preparar despliegue público (hecha):** frontend en Vercel (Root Directory `frontend`) y API en la PC expuesta con el dominio fijo gratuito de ngrok. `NEXT_PUBLIC_API_URL` como única variable del frontend y todas las llamadas envían `ngrok-skip-browser-warning: true`; CORS configurable con `CORS_ORIGINS` (incluye `Authorization` y esa cabecera); seed con `SEED_PASSWORD` obligatoria salvo `ENV=development`; contraseña fuera de `DEMO.md` y de la salida de `DEMO_INICIAR.bat`; `DEMO_PUBLICO.bat` arranca todo, no abre el login local y levanta ngrok sin tokens en el archivo; `.gitignore` verificado; pasos en `docs/DESPLIEGUE.md`.
  Aceptación: `pytest -q`, `npm run lint` y `npm run build` en verde.

- **T6.2 Demo gratuita Modal + Neon + Vercel + Auth0 (esta tarea):** limpieza de artefactos, script `backend/scripts/ingestar_neon.bat` para ingestar corpus oficial a Neon desde PC (Ollama local, embeddings `nomic-embed-text` 768), ajustes RAG/UI (LLM_THINK/LLM_NUM_CTX, origen web marcado y etiqueta en UI, endpoint `POST /asistente/calentar`), `modal_app.py` mínimo (API CPU scale-to-zero + clase `Llm` GPU T4 scale-to-zero, sin endpoint público GPU, sin Redis/worker/corpus fake), proveedor `modal` seleccionable por env, docs y `.env` de ejemplo.
  Aceptación: `pytest -q`, `npm run lint` y `npm run build` en verde. Sin `modal deploy` automático. Sin tocar `app/engine` ni debilitar validador de citas.

### Pendientes (no ejecutar sin tarea)
- Pruebas con el Excel real del gerente / batería completa.
- Cargas y cruces en la nube (requiere Redis + worker y diseño de almacenamiento).
- Validador de citas más estricto (cobertura de afirmaciones).
- Diseño del chat (UX, historial, streaming si aplica).
- Historial de chats por usuario/empresa.

## Roles y entrenamiento supervisado

Diseño de referencia: `docs/DISENO.md` §9. La IA no se reentrena; se mejora únicamente con respuestas, correcciones, documentos, sinónimos/typos y enlaces oficiales aprobados. Cliente = solo consulta; especialista/entrenador (4-5) = consulta y propone; supervisor/revisor = revisa, comenta y aprueba/rechaza; superadmin = evalúa cualitativamente resultados. Ninguna aprobación activa `verificado: true` sin decisión humana explícita del supervisor.

> **Bloqueo pendiente del gerente:** confirmar por escrito el significado exacto de **Guardar**, **Borrar** y **Corregir**: objeto afectado, estado resultante, alcance, borrado lógico/físico, posibilidad de deshacer y qué se envía a revisión. No implementar esos botones ni sus transiciones mientras esta definición esté pendiente.

### Fase A — Enlaces oficiales y normalización

**T7.A Enlaces directos, typos y citas visibles**

Crear en Neon la tabla de enlaces oficiales (`nombre`, `url`, `sinonimos`, revisión/vigencia) y la tabla de normalización de consultas, ambas con aprobación supervisada y auditoría. Normalizar antes de recuperar, incluyendo inicialmente `lwy → ley` y `delarscion → declaración`. Resolver «dame el link/enlace/url/hipervínculo de X» directamente desde enlaces aprobados, sin LLM. Convertir `[F#]` en notas clicables a sus citas u ocultarlos solo cuando la cita ya esté visible, sin tocar el validador.

**Infraestructura nueva requerida:** migraciones/tablas en Neon y mantenimiento supervisado. Reutiliza Auth0, API Modal y frontend Vercel. **No requiere Redis, worker, almacenamiento externo ni otro servicio.**

**Criterios de aceptación:**
1. Una URL solo se publica si es HTTPS, pertenece a un dominio permitido y tiene aprobación del supervisor; borradores/rechazados nunca se devuelven como oficiales.
2. Para cada forma «link», «enlace», «url» e «hipervínculo», una coincidencia aprobada devuelve el enlace clicable y una prueba con espía confirma **cero llamadas al LLM**. Una consulta sin coincidencia no inventa URL.
3. `lwy` y `delarscion` se normalizan como se indicó; las equivalencias no aprobadas no se aplican y una pregunta que pide explicación no se confunde con una solicitud de enlace.
4. Los `[F#]` no quedan como texto suelto: abren su cita o desaparecen cuando la tarjeta de cita correspondiente está disponible. Las citas y el validador siguen intactos.
5. Cliente no administra enlaces/sinónimos; entrenador propone pero no se autoaprueba; supervisor decide. `pytest`, lint y build en verde.

### Fase B — Evaluación, aprobación y panel de actividad

**T7.B Guardar/Borrar/Corregir y supervisión en Neon**

Implementar las acciones de evaluación solo después de resolver el bloqueo del gerente. Registrar propuestas, versiones, correcciones, decisiones y comentarios en Neon; publicar para futuras consultas únicamente respuestas/correcciones aprobadas. Añadir panel del supervisor con actividad por especialista y período, archivos pendientes cuando exista la fase C y visión cualitativa para superadmin.

**Infraestructura nueva requerida:** tablas/migraciones en Neon y vistas en el frontend actual; roles/claims en el Auth0 existente. **No requiere Redis ni workers**, porque las operaciones son escrituras cortas. No se habilita almacenamiento de archivos en esta fase.

**Criterios de aceptación:**
1. La especificación confirmada de Guardar/Borrar/Corregir queda anexada y las transiciones implementadas coinciden exactamente con ella; la historia y `bitacora` permanecen append-only.
2. Cliente recibe 403/sin controles para evaluar, subir o aprobar. Los 4-5 entrenadores consultan y proponen, pero no pueden aprobar su propio trabajo. Supervisor aprueba/rechaza y comenta; superadmin accede al análisis cualitativo.
3. Solo respuestas y correcciones aprobadas se publican como conocimiento; rechazos y borradores no mejoran ni contaminan el contexto. Cada versión conserva autor, revisor, fecha, comentario y consulta de origen.
4. El panel filtra por especialista/período/estado y muestra propuestas, pendientes, aprobaciones, rechazos, correcciones y comentarios sin exponer datos de otra empresa (RLS verificada con dos empresas).
5. Una prueba demuestra que el flujo funciona sin Redis. `verificado: true` permanece desactivado salvo decisión expresa e independiente del supervisor. `pytest`, lint y build en verde.

### Fase C — Subida de archivos en cuarentena e ingesta aprobada

**T7.C1 Carga externa, hash y antivirus**

Permitir al entrenador archivos de hasta 1 GB mediante URL prefirmada a almacenamiento externo privado de cuarentena. Validar tamaño real, tipo y `sha256`; escanear con ClamAV en worker y registrar estados, firma y errores. No escribir en el corpus oficial durante la carga o el escaneo.

**T7.C2 Revisión, aprobación e ingesta asíncrona**

El supervisor revisa el archivo limpio, comenta y aprueba/rechaza. Solo la aprobación habilita otro job de ingesta idempotente desde la zona aprobada. La verificación es una decisión expresa adicional del supervisor, nunca un efecto automático de subir, escanear o aprobar. Los archivos rechazados o infectados nunca llegan al corpus oficial.

**Infraestructura nueva requerida:** almacenamiento S3-compatible con cuarentena y zona aprobada separadas (R2 recomendado; B2 como alternativa a cotizar), Redis compatible con ARQ/TLS, workers de escaneo e ingesta, ClamAV con firmas actualizadas y metadatos en Neon. **Esta fase sí requiere Redis y worker**; sin ellos la carga queda deshabilitada. Costos y supuestos: `docs/DISENO.md` §9.5 (100 GB ≈ USD 1.50/mes en R2 antes de capa gratuita/operaciones; Redis puede iniciar en capa gratuita; worker/embeddings variable por medir).

**Criterios de aceptación:**
1. Un archivo de 1 GB se sube directo al almacenamiento sin cargar su contenido completo en memoria de la API; uno que exceda el límite se rechaza. El bucket no es público y las rutas de cuarentena nunca coinciden con el corpus oficial.
2. Un archivo de prueba malicioso reconocido por ClamAV y uno corrupto quedan bloqueados; en ambos casos no existe ingesta ni publicación. Un limpio pasa a `pendiente_revision`, con hash, resultado, firma antivirus y fecha auditados.
3. Cliente no puede subir; entrenador sí, sin aprobar; solo supervisor revisa/aprueba/rechaza y comenta. Reintentar el mismo hash no duplica objetos, jobs ni fuentes.
4. Sin aprobación no hay job de ingesta; tras aprobar, la ingesta ocurre únicamente en worker. `verificado: true` solo aparece cuando el supervisor lo decidió expresamente y queda su identidad/fecha en auditoría.
5. Las pruebas cubren los estados `cuarentena`, `escaneando`, `pendiente_revision`, `rechazado`, `aprobado_pendiente_ingesta`, `ingestando`, `ingestado` y `error`; una caída/reintento no salta estados ni duplica conocimiento.
6. Se ejecuta un piloto con archivos reales autorizados para medir minutos/costo de escaneo e ingesta, se documenta la retención/eliminación de rechazados y se actualiza el costo estimado antes de producción. `pytest`, lint y build en verde.

