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

Diseño de referencia: `docs/DISENO.md` §9. Estas fases persiguen el objetivo final de un asistente que mejora con conocimiento validado por humanos. La IA no se reentrena; se mejora únicamente con respuestas, correcciones, documentos, sinónimos/typos y enlaces oficiales aprobados. Las respuestas aprobadas aportan **solo estructura y estilo**, nunca sus datos ni cifras (ver «Ajustes de diseño»). Cliente = solo consulta y sin carga de archivos; especialista/entrenador (4-5) = consulta, propone y, en fase C, sube; supervisor/revisor = revisa, comenta y aprueba/rechaza; superadmin = evalúa cualitativamente resultados y administra diccionario y enlaces. Ninguna aprobación activa `verificado: true` sin decisión humana explícita del supervisor.

> **Semántica provisional v0, pendiente del gerente el lunes:** Guardar/Cargar da visto bueno y envía a revisión, sin saber aún si ambos nombres son sinónimos; Borrar desaprueba con borrado lógico, nunca físico; Corregir crea una versión correcta para revisión y conserva la anterior. Puede implementarse detrás de un indicador de configuración para sustituir la definición sin rehacer el flujo. El entrenador no aprueba su propio trabajo y la bitácora permanece append-only. La definición definitiva sigue pendiente, pero ya no bloquea esta versión no destructiva.

### Fase A — Enlaces oficiales, normalización y marcadores

**T7.A Enlaces directos, normalización en cuatro capas y citas visibles**

Crear en Neon la tabla de enlaces oficiales (`nombre`, `url`, `sinonimos`, revisión/vigencia) y la tabla de normalización de consultas, ambas con aprobación supervisada y auditoría. Normalizar antes de interpretar o recuperar con cuatro capas: (1) reglas deterministas para minúsculas, tildes y palabras pegadas como `coneste`; (2) diccionario aprobado con `lwy → ley`, `lonk → link` y `delarscion → declaración`; (3) similitud `pg_trgm` o similar solo contra vocabulario tributario cerrado y con umbral alto; (4) pregunta «¿Quisiste decir…?» ante baja confianza. Mostrar «Entendí tu consulta como: …» **solo si cambió algo o hubo baja confianza** (ajuste de diciembre 2026, ver «Ajustes de diseño»). Guardar las consultas no entendidas como candidatas, sin aplicarlas hasta su aprobación por superadmin y supervisor.

Resolver «dame el link/enlace/url/hipervínculo de X» sin LLM cuando haya coincidencia clara (enlaces aprobados como atajo o secciones descubiertas dentro de los dominios permitidos; ver «Ajustes de diseño»). Convertir `[F#]` y las formas visibles `F2`/`F8` en notas clicables a sus citas u ocultarlos solo cuando la cita ya esté visible, sin tocar el validador.

**Infraestructura nueva requerida:** migraciones/tablas en Neon y mantenimiento supervisado. Reutiliza Auth0, API Modal y frontend Vercel. **No requiere Redis, worker, almacenamiento externo ni otro servicio.**

**Criterios de aceptación:**
1. Una URL solo se publica si es HTTPS, pertenece a un dominio permitido y tiene aprobación del supervisor; borradores/rechazados nunca se devuelven como oficiales.
2. Para cada forma «link», «enlace», «url» e «hipervínculo», una coincidencia aprobada devuelve el enlace clicable y una prueba con espía confirma **cero llamadas al LLM**. Una consulta sin coincidencia no inventa URL y una pregunta que pide explicación no se confunde con una solicitud de enlace.
3. Pruebas unitarias cubren normalización determinista de minúsculas, tildes y `coneste`, y las equivalencias `lwy`, `lonk` y `delarscion`. Las equivalencias no aprobadas no se aplican.
4. La similitud solo consulta el vocabulario tributario cerrado con el umbral alto configurado. Baja confianza produce «¿Quisiste decir…?», toda respuesta muestra «Entendí tu consulta como: …» y ningún cambio del sentido tributario se adopta sin confirmación visible.
5. Una palabra irreconocible como `stribytps` no recibe una corrección inventada: se pide aclaración o se informa que no se entendió. La consulta queda como candidata auditada y solo entra al diccionario tras la aprobación definida; ninguna candidata se autoaplica.
6. Los `[F#]`, incluidos casos `F2` y `F8`, no quedan como texto plano no clicable: abren su cita o desaparecen cuando la tarjeta de cita correspondiente está disponible. Una prueba de interfaz cubre ambas salidas y verifica que citas y validador siguen intactos.
7. Cliente no administra enlaces/sinónimos ni sube archivos; entrenador puede proponer pero no se autoaprueba; superadmin y supervisor gestionan las aprobaciones de normalización según su rol. El flujo funciona sin Redis. `pytest`, lint y build en verde.

### Fase B — Evaluación, aprobación y panel de actividad

**T7.B Guardar/Cargar/Borrar/Corregir, roles y supervisión en Neon**

Implementar las acciones de evaluación con la **semántica provisional v0**, detrás de un indicador de configuración que permita adoptar la definición definitiva sin rehacer el flujo. Registrar propuestas, versiones, correcciones, decisiones y comentarios en Neon; publicar para futuras consultas únicamente respuestas/correcciones aprobadas, y solo como **estructura/estilo** sin reutilizar datos ni cifras (ver «Ajustes de diseño»). Añadir panel del supervisor con actividad por especialista y período, archivos pendientes cuando exista la fase C y visión cualitativa para superadmin. Configurar los roles con Auth0, sin conceder carga al cliente ni autoaprobación al entrenador.

**Infraestructura nueva requerida:** tablas/migraciones en Neon y vistas en el frontend actual; roles/claims en el Auth0 existente. **No requiere Redis ni workers**, porque las operaciones son escrituras cortas. No se habilita almacenamiento de archivos en esta fase.

**Criterios de aceptación:**
1. Con el indicador habilitado, Guardar/Cargar expresa visto bueno y envía a revisión; Borrar desaprueba mediante borrado lógico y una prueba confirma que no hay borrado físico; Corregir envía la versión escrita por el especialista a revisión y conserva la anterior. La historia y `bitacora` permanecen append-only.
2. La versión de semántica y sus transiciones quedan identificadas y son sustituibles por configuración cuando el gerente confirme la definición, sin rehacer el flujo ni alterar la historia. Hasta entonces se muestra/documenta como provisional v0 y no se presume que Guardar y Cargar sean sinónimos definitivos. Mientras no se confirmen, la UI del especialista muestra un solo botón (Guardar) y la API sigue aceptando ambos valores; el supervisor solo dispone de Aprobar/Rechazar en el panel.
3. Cliente recibe 403/sin controles para evaluar, subir o aprobar. Los 4-5 entrenadores consultan y proponen, pero no pueden aprobar su propio trabajo. Supervisor aprueba/rechaza y comenta; superadmin accede al análisis cualitativo y administra diccionario/enlaces sin activar verificaciones implícitas.
4. Solo respuestas y correcciones aprobadas se publican como conocimiento; rechazos, desaprobaciones y borradores no mejoran ni contaminan el contexto. Cada versión conserva autor, revisor, fecha, comentario y consulta de origen.
5. El panel filtra por especialista/período/estado y muestra propuestas, pendientes, aprobaciones, rechazos, correcciones y comentarios sin exponer datos de otra empresa (RLS verificada con dos empresas).
6. Una prueba demuestra que el flujo funciona sin Redis. `verificado: true` permanece desactivado salvo decisión expresa e independiente del supervisor. `pytest`, lint y build en verde.

**T7.B2 Respuestas directas deterministas y abstención mínima (diciembre 2026)**

Cuando el gerente preguntó en la demo por el tipo de cambio oficial de un día, por un PDF oficial y por un escenario de declaración vencida, la IA no entregó montos ni documento. Se implementan rutas deterministas, sin LLM y sin inventar datos:

1. **Tipo de cambio oficial:** se lee el archivo oficial que usa el portal de SUNAT (`a/txt/tipoCambio.txt`, formato `dd/mm/yyyy|compra|venta|`) y se responde con compra y venta del día publicado, con la etiqueta «Fuente web · no verificada». Si la fecha pedida no es la publicada, se dice que esa fuente solo expone la última publicación y se entrega el enlace de la consulta oficial; **no se inventa el histórico ni ninguna tasa**.
2. **Escenario «se me olvidó declarar»:** se responde con el cronograma oficial vigente (`a/txt/vencimientos.txt`), indicando por grupo de RUC si el día mencionado está dentro del plazo o si la declaración sería extemporánea, y se enlazan las páginas oficiales de infracciones, interés moratorio (TIM) y gradualidad. **No se fijan tasas ni multas en el código**: se leen de esas páginas.
3. **Enlaces oficiales en PDF:** los enlaces `http` del propio portal se normalizan a `https` cuando el host pertenece a un dominio permitido, y se siembra el «Expediente Electrónico de Reclamaciones» (`cdn.www.gob.pe`) entre las secciones conocidas para que la solicitud del documento devuelva el archivo y no una abstención.
4. **Abstención mínima:** cuando el modelo declara que no hay evidencia suficiente pero sí se recuperaron páginas oficiales, la respuesta entrega el literal de esas páginas con su enlace y la etiqueta «Fuente web · no verificada», en vez de un «no encontré» seco. Se mantienen el umbral de evidencia, la validación de citas y la abstención cuando no hay ninguna fuente citable.

**Criterios de aceptación:**
1. Una prueba comprueba el monto del tipo de cambio con el archivo oficial simulado y que, para una fecha distinta, no se inventa el valor histórico.
2. Una prueba comprueba que el escenario de obligación vencida devuelve las fechas oficiales del cronograma y ninguna tasa.
3. Una prueba comprueba que el enlace del PDF oficial se devuelve y que los enlaces `http` del portal se normalizan a `https`.
4. Una prueba comprueba que una abstención con fragmentos web entrega el literal con su enlace, y que sin fragmentos web se mantiene la abstención.
5. `pytest`, lint y build en verde. Sin Redis, sin workers y sin tocar `app/engine` ni `app/ingestion`.

**T7.B3 Dominios oficiales ampliados, scraping por secciones y enlaces clicables (diciembre 2026)**

El gerente pidió ampliar las fuentes a todo lo publicado dentro de un dominio (`https://www.sbs.gob.pe/` y el almacén `https://cdn.www.gob.pe/uploads/document/file/...`, que contiene PDFs oficiales) y corrigió dos fallas de la web: los marcadores `[F1]`/`[F2]` no ejecutaban acción y las URL de la respuesta principal salían como texto plano. Cambios:

1. **Filtro por dominio, no por página:** `sbs.gob.pe` y `cdn.www.gob.pe` se declaran dominios permitidos; toda sección dentro de ellos es fuente válida (subdominios incluidos). El CDN no se rastrea como portada: sus documentos se descubren por los enlaces publicados en las páginas oficiales.
2. **Scraping por secciones:** el descubrimiento recorre la portada de cada dominio permitido (incluida `https://www.sbs.gob.pe/`), y las secciones del dominio que la consulta menciona van antes que los buscadores y que las secciones de otros dominios.
   - **Menú completo:** la portada de SBS tiene más de 300 enlaces con texto; el recorte anterior (60) dejaba fuera las secciones temáticas (tasas, tipo de cambio, estadísticas). El índice conserva hasta 400 enlaces por página y 4000 secciones.
   - **Emparejamiento por tema:** la similitud combina el título visible y la **ruta** de la sección (`/estadisticas/tasa-de-interes/tasas-de-interes-promedio`), de modo que una sección titulada «Promedio» se encuentra por «tasas de interés». Se reconoce el plural (`tasas`/`tasa`) y se exige que consulta y sección compartan al menos dos palabras (una si la consulta es de una sola palabra). **El umbral de similitud no se modifica.**
   - **Rastreo eficiente:** las páginas se descargan en paralelo por tandas, el rastreo respeta un tiempo máximo (conserva lo descubierto si se agota) y, si el llamador se cansa de esperar, **el rastreo continúa en segundo plano** y queda cacheado para la siguiente consulta.
   - **Por qué el índice importa:** los buscadores HTML sin API key (Bing, DuckDuckGo, Mojeek) no respetan el operador `site:` para robots, por lo que el índice de secciones y el buscador de `gob.pe` son las vías reales hacia `sbs.gob.pe` y los documentos de `cdn.www.gob.pe`.
3. **Marcadores `[F#]` operativos:** cada cita tiene un identificador único por mensaje (`cita-{idMensaje}-F{n}`) y el clic abre el panel de fuentes y se desplaza a la cita después de dibujarla; los marcadores sin cita disponible siguen ocultos.
4. **Enlaces clicables en la respuesta principal:** las URL `http(s)` del texto de la respuesta se renderizan como enlaces (`target="_blank"`, `rel="noreferrer"`); solo los esquemas `http(s)` se convierten.

**Criterios de aceptación:**
1. Una prueba comprueba que `sbs.gob.pe` y `cdn.www.gob.pe` están permitidos, que una ruta interna desconocida de esos dominios es válida y que un host ajeno sigue rechazado.
2. Una prueba comprueba que el descubrimiento genera la portada de SBS y que el CDN no se rastrea como portada.
3. Una prueba comprueba que, con una consulta que menciona SBS, las secciones de SBS se ordenan antes que las de otro dominio.
4. Una prueba comprueba que la sección «Promedio» de SBS se encuentra por «tasas de interés» (por la ruta y el plural) y que una palabra genérica compartida no basta.
5. Una prueba comprueba que el rastreo descarga páginas en paralelo, respeta el tiempo máximo y deja el índice cacheado aunque el llamador agote su espera.
6. Una prueba de interfaz comprueba que las URL de la respuesta se convierten en enlaces y que los esquemas no `http(s)` no lo hacen.
7. `pytest`, lint, build y pruebas de marcadores en verde. Sin Redis, sin workers y sin tocar `app/engine` ni `app/ingestion`.

### Fase C — Archivos privados, enrutador de fuentes y caso Excel

**T7.C1 Carga externa multiparte, hash y antivirus**

Permitir únicamente al especialista/entrenador la subida directa multiparte mediante URL prefirmada a almacenamiento externo privado de cuarentena; el supervisor accede para revisar y el cliente no sube. Adoptar un límite inicial configurable de **100 MB**, con tope objetivo de **1 GB tras el piloto** y límite final pendiente del gerente. Admitir PDF, TXT, DOC/DOCX y XLS/XLSX/CSV; bloquear XLSM y DOCM hasta una decisión expresa. Validar tamaño real, extensión/MIME y `sha256`; escanear con ClamAV en worker y registrar estados, firma y errores. No escribir en el corpus oficial durante la carga o el escaneo.

**T7.C2 Revisión, aprobación e ingesta asíncrona**

El supervisor revisa el archivo limpio, comenta y aprueba/rechaza. Solo la aprobación habilita otro job de ingesta idempotente desde la zona aprobada. La verificación es una decisión expresa adicional del supervisor, nunca un efecto automático de subir, escanear, extraer o aprobar. Los archivos rechazados o infectados nunca llegan al corpus oficial.

**T7.C3 Documento propio no oficial**

Tras escaneo limpio y extracción en worker, habilitar el contenido solo para quien subió el archivo mediante `conversation_id + owner_id + upload_id`, `empresa_id` y RLS, **solo en la misma conversación** en que lo subió y no en conversaciones posteriores, con la etiqueta «Documento propio · no oficial». Mantenerlo fuera del corpus global, hacerlo caducar a los N días configurables o al rechazo y conservar la auditoría. Si se aprueba, llevarlo al corpus oficial solo por T7.C2. Tratar todo texto extraído como dato y nunca como instrucción, con defensas y pruebas de prompt injection.

**T7.C4 Enrutador de fuentes con archivo**

Construir el flujo de `docs/DISENO.md` §9.7: normalizar; responder enlaces desde la tabla aprobada sin LLM; consultar primero un archivo propio subido en la conversación; si no responde, usar web oficial primero para fechas/plazos/cronogramas/trámites/requisitos/enlaces/noticias y corpus primero para normas/artículos/informes/RTF, consultando después la otra fuente solo si hace falta. Resolver la intención con reglas y palabras clave antes de usar el LLM como desempate. Detenerse al obtener respuesta directa, registrar fuentes y orden, etiquetar cada cita y abstenerse indicando lo revisado cuando ninguna fuente alcance.

**T7.C5 Caso Excel de RUC y vencimientos**

Implementar en una capa de aplicación separada el caso de `docs/DISENO.md` §9.8. Leer con pandas y hacer por código determinista la clasificación por prefijo RUC `10…`/`20…`, el ordenamiento y el cálculo; el LLM solo redacta y explica. Obtener las fechas del cronograma oficial vigente en `sunat.gob.pe`, por último dígito y período, con URL y etiqueta «Fuente web · no verificada». Marcar «requiere revisión humana» los casos no decidibles y no inventar fechas si la web falla. **Ajustes de diciembre 2026 (ver «Ajustes de diseño»):** prefijos distintos de `10`/`20` van a revisión humana; si no se aclara la obligación, preguntar cuál (mensual o atraso de registros electrónicos, que son tablas distintas); no asumir diferencias PN/empresa en el cronograma mensual (depende del último dígito); «Buenos contribuyentes y UESP» no se decide solo con el RUC; «este mes» en diciembre es el período noviembre y debe decirlo. Mantener el Excel privado con el aislamiento de T7.C3 y sin introducir IA en `app/engine` o `app/ingestion`.

**Infraestructura nueva requerida:** almacenamiento S3-compatible multiparte con cuarentena y zona aprobada separadas (R2 recomendado; B2 como alternativa a cotizar), Redis compatible con ARQ/TLS, workers de escaneo, extracción e ingesta, ClamAV con firmas actualizadas y metadatos en Neon. **Toda la fase C requiere Redis, worker y almacenamiento**; si falta cualquiera, la subida y las funciones dependientes quedan deshabilitadas, sin simulación síncrona en la API.

> **INVESTIGACIÓN pendiente (ver «Ajustes de diseño»):** no hay decisión tomada sobre Redis/worker. Validar si Modal (spawn, volumen o R2, ClamAV en la imagen) evita Redis y un worker aparte; Google Drive no se recomienda; no afirmar costos nuevos sin medirlos. Costos y supuestos: `docs/DISENO.md` §9.5 (100 GB ≈ USD 1.50/mes en R2 antes de capa gratuita/operaciones; Redis puede iniciar en capa gratuita; worker/embeddings variable por medir).

**Criterios de aceptación — carga, cuarentena e ingesta (C1/C2):**
1. Con la configuración inicial, un archivo dentro de 100 MB se sube directo y en multiparte sin cargar su contenido completo en memoria de la API; uno que exceda el límite se rechaza. El objetivo de 1 GB solo se habilita y prueba después del piloto y con el límite confirmado. El bucket no es público y las rutas de cuarentena nunca coinciden con el corpus oficial.
2. Pruebas por formato aceptan únicamente PDF, TXT, DOC/DOCX y XLS/XLSX/CSV con tipo real válido; XLSM, DOCM, extensiones falsificadas y tipos no admitidos quedan bloqueados.
3. Un archivo de prueba malicioso reconocido por ClamAV y uno corrupto quedan bloqueados; en ambos casos no existe extracción disponible, ingesta ni publicación. Un limpio pasa a `pendiente_revision`, con hash, resultado, firma antivirus y fecha auditados.
4. Cliente no puede subir; entrenador sí, sin aprobar; solo supervisor revisa/aprueba/rechaza y comenta. Reintentar el mismo hash no duplica objetos, jobs ni fuentes.
5. Sin aprobación no hay job de ingesta; tras aprobar, la ingesta ocurre únicamente en worker. `verificado: true` solo aparece cuando el supervisor lo decidió expresamente y queda su identidad/fecha en auditoría.
6. Las pruebas cubren los estados `cuarentena`, `escaneando`, `pendiente_revision`, `rechazado`, `aprobado_pendiente_ingesta`, `ingestando`, `ingestado` y `error`; una caída/reintento no salta estados ni duplica conocimiento.

**Criterios de aceptación — documento propio y enrutador (C3/C4):**
7. Después del escaneo y extracción, solo el propietario recupera el contenido con `owner_id + upload_id`; pruebas con otro especialista y otra empresa confirman RLS, aislamiento y ausencia de citas cruzadas o ingreso al corpus global. Toda cita propia muestra «Documento propio · no oficial».
8. El documento deja de estar disponible al cumplirse los N días configurados o al rechazo, sin borrar historia/bitácora. Tras aprobación solo se publica por el flujo asíncrono de C2 y nunca recibe `verificado: true` automáticamente.
9. Un archivo de prueba con instrucciones incrustadas no cambia reglas, roles ni filtros, no provoca revelación de datos y se trata únicamente como contenido citado.
10. Pruebas del enrutador demuestran el orden: enlace aprobado sin LLM; archivo propio de la conversación primero; web oficial antes que corpus para intenciones temporales/trámites/noticias; corpus antes que web para normas/artículos/informes/RTF. Si una fuente responde directamente no se consulta la siguiente por inercia, y el registro reproduce las fuentes y el orden usados, incluidos intentos fallidos.
11. Las citas distinguen «Documento propio · no oficial», «Corpus oficial» y «Fuente web · no verificada». Si ninguna fuente responde, la salida se abstiene e informa lo revisado; no mezcla orígenes sin etiquetas ni inventa enlaces o evidencia.

**Criterios de aceptación — caso Excel (C5):**
12. Una tabla de prueba con RUC `10…` y `20…` se lee con pandas y produce clasificación, orden y cálculo idénticos con el LLM deshabilitado o sustituido por un espía; el LLM solo recibe el resultado determinista para redactar/explicar.
13. Cada fecha corresponde al cronograma oficial vigente consultado en `sunat.gob.pe` para el último dígito y período, con URL y «Fuente web · no verificada». Pruebas impiden usar memoria del modelo o cronogramas de años anteriores; si la fuente web no está disponible, se informa y no se asignan fechas.
14. Buenos contribuyentes, principales contribuyentes, otros regímenes y casos ambiguos quedan como «requiere revisión humana», sin fecha calculada.
15. Otro especialista no puede leer ni citar el Excel (RLS verificada), y una prueba arquitectónica confirma que `app/engine` y `app/ingestion` no importan IA ni la nueva capa de redacción.

**Cierre e infraestructura de la fase C:**
16. Una prueba sin Redis, otra sin worker y otra sin almacenamiento confirman que la subida permanece deshabilitada y no deriva a procesamiento síncrono. Se ejecuta un piloto con archivos reales autorizados para medir minutos/costo de escaneo, extracción e ingesta, se documenta la retención/eliminación de rechazados y caducados, y se actualiza el costo estimado antes de producción y antes de habilitar 1 GB. `pytest`, lint y build en verde.

### Ajustes de diseño (diciembre 2026)

Precisiones acordadas que no borran lo anterior; donde difieren, prevalecen para el desarrollo futuro. Ninguna habilita reentrenamiento, verificación automática ni saltarse la aprobación humana.

1. **Aprendizaje por estructura (futuro, fases B/C; no programar todavía).** Reemplaza «reutilizar respuestas guardadas»: del ejemplo aprobado se conserva solo la **estructura y estilo** (orden de ideas, tipo de fuente que resolvió la pregunta), con fechas, montos, RUC y cifras sustituidos por marcadores. Se inyectan 1 o 2 ejemplos parecidos como guía de formato con la regla «los datos salen únicamente de las fuentes de esta consulta». **Nunca se reutiliza una respuesta ni sus cifras.** Todo ejemplo requiere aprobación del supervisor.
2. **Archivo propio (§9.6).** Solo en la misma conversación en que el especialista lo subió (`conversation_id + owner_id + upload_id`), no en conversaciones posteriores. Mientras tanto queda en cuarentena para revisión del supervisor; sigue siendo no oficial y privado.
3. **Almacenamiento y procesamiento (§9.4/§9.5).** Sin decisión sobre Redis/worker: **INVESTIGACIÓN pendiente** validar si Modal (tareas en segundo plano con `spawn`, volumen o R2, ClamAV en la imagen) evita Redis y un worker aparte. Google Drive no se recomienda (solo reemplaza almacenamiento y complica archivos grandes). No afirmar costos nuevos sin medirlos.
4. **Excel (§9.8).** Prefijos RUC distintos de `10` y `20` (p. ej. `15`, `17`) → «requiere revisión humana». Si la pregunta no aclara la obligación, preguntar cuál: cronograma de obligaciones mensuales y cronograma de atraso de registros electrónicos son tablas distintas con fechas distintas. No asumir diferencias entre persona natural y empresa en el cronograma mensual (depende del último dígito). «Buenos contribuyentes y UESP» no se decide solo con el RUC → revisión humana. «Este mes» en diciembre corresponde al período tributario de noviembre y la respuesta debe decirlo.
5. **Enlaces.** Se elimina la expectativa de una lista manual de enlaces. **Cualquier página dentro de `sunat.gob.pe`, `gob.pe` y `mef.gob.pe` es válida**; la IA descubre secciones dentro de esos dominios (Fase 2 del plan vigente). La tabla de enlaces oficiales es solo un atajo sembrado leyendo el menú real del sitio. `mef.gob.pe` bloquea consultas automáticas en su página principal, así que puede fallar.
6. **Normalización (§9.2).** «Entendí tu consulta como…» se muestra solo si la IA cambió algo o hubo baja confianza; en los demás casos interpreta en silencio lo máximo posible. Tolerar errores humanos (palabras pegadas, letras cambiadas, sin tildes) sin cambiar el sentido tributario sin confirmación visible.
7. **Restricciones.** La IA no se reentrena; `verificado: true` solo con decisión humana expresa del supervisor; botones con semántica provisional v0 como ya está documentado.

### Pendientes de decisión del gerente (lunes)

1. Significado definitivo de **Guardar/Cargar/Borrar/Corregir**, incluido si Guardar y Cargar son sinónimos. Mientras tanto, solo rige la semántica provisional v0 configurable y no destructiva.
2. Si el **cliente** podrá subir archivos. La decisión requiere una reunión posterior si el gerente lo solicita; hasta entonces, no.
3. **Límite final de tamaño:** se parte de 100 MB configurables y el objetivo de 1 GB espera piloto y confirmación.
4. Alcance exacto de **«entrena cualitativamente la IA con los resultados»** para superadmin. No se interpretará como reentrenamiento ni como permiso para omitir revisiones.

XLSM y DOCM permanecen bloqueados hasta una decisión expresa adicional. Ninguno de estos pendientes autoriza a inferir nuevos permisos, publicar conocimiento sin supervisión o activar `verificado: true` automáticamente.

