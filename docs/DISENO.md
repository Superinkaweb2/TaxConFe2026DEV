# CHULLPI — Diseño técnico del MVP (7 días)

Arquitectura, modelo de datos, pipeline RAG, plan y arranque · FF Asesoría Fiscal · Diciembre 2026

## 0. Principios de escalabilidad (guían todo lo demás)

- **API sin estado.** FastAPI no guarda nada en memoria de proceso. Se escala horizontalmente con más réplicas detrás de un balanceador.
- **Todo lo pesado va a una cola.** Cargas, cruces, cálculo 621/617 e ingesta RAG corren en workers separados. Se escalan por tipo de cola (`import`, `engine`, `rag`) sin tocar la API.
- **Trabajos idempotentes.** Cada carga tiene `sha256` y cada cálculo tiene `hash_inputs`. Reintentar o re-subir nunca duplica datos.
- **Multi-tenant real desde el día 1.** Toda tabla de negocio lleva `empresa_id`. Se refuerza con Row Level Security (RLS) en PostgreSQL, no solo con filtros en el código.
- **Particionamiento.** `comprobante` se particiona por hash de `empresa_id`; `bitacora` por mes. Hoy son \~31 mil líneas/mes (9 empresas); con 500 empresas serían \~1.7 millones/mes, que PostgreSQL maneja bien con este diseño.
- **Archivos fuera de la BD.** Los originales van a almacenamiento de objetos (MinIO en local, S3/compatible en producción). Postgres solo guarda la referencia y el hash.
- **Proveedores intercambiables.** El LLM y los embeddings van detrás de interfaces (`LLMProvider`, `EmbeddingProvider`). Cambiar Ollama por un modelo grande o una API comercial con zero-data-retention es configuración, no código.
- **Motor de reglas versionado.** Cada regla y cada cálculo registran su versión. Una declaración de hace 6 meses se puede reproducir con las reglas de esa fecha.
- **Del monolito modular a servicios.** MVP = un repo con módulos con fronteras claras (`ingestion`, `engine`, `alerts`, `rag`). Si algo necesita escalar solo, se extrae sin reescribir.

## 1. Arquitectura general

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
            └──────┬───────┘   └──────────────┘ └──────┬──────┘
                   ▼                                    ▼
            ┌──────────────┐                    ┌───────────────┐
            │ MinIO / S3   │                    │ Ollama (local)│◀── FastAPI /chat
            │ archivos     │                    │ o LLM nube    │    (solo lectura)
            └──────────────┘                    └───────────────┘
```

**Flujo de una carga (asíncrono y paralelo):**

1. El usuario sube el archivo (idealmente con URL prefirmada directo a MinIO/S3, para que la API no cargue con el archivo). Se crea un registro `carga` en estado `pendiente`.
2. La API encola `import_file(carga_id)` y responde de inmediato. La UI sigue el progreso por SSE.
3. El worker `import` parsea (pandas/openpyxl), normaliza al esquema `comprobante` y hace inserción masiva con `COPY`. Marca la carga como `procesada`.
4. Al terminar, se encola `run_cruces(empresa, periodo)`. Cada empresa y período es un job independiente, así que las 9 empresas corren en paralelo sin bloquearse.
5. El motor genera alertas, luego `run_calculo(empresa, periodo, '621')` y `'617'`, y deja la traza casilla por casilla.
6. La UI muestra tablero de alertas, casillas con su traza, y el chat consultor.

**Frontera dura Nivel 1 / Nivel 2:**

- El módulo `engine` no importa nada de `rag` ni de ningún cliente LLM. Se puede forzar con una regla de importaciones en CI (`import-linter`).
- El módulo `rag` tiene solo permisos de lectura sobre alertas y comprobantes. Usa un rol de BD de solo lectura.
- Cualquier texto generado por IA que vaya al cliente es un `borrador` que requiere aprobación humana registrada en bitácora.

## 2. Base de datos (PostgreSQL + pgvector)

### 2.1 Aislamiento multi-tenant

Se usa un solo esquema con `empresa_id` en cada tabla de negocio y RLS. Es lo más simple de operar y escala bien hasta cientos de empresas. Si un cliente grande exigiera aislamiento físico, la ruta es moverlo a su propia base sin cambiar el modelo.

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- Roles
CREATE TYPE rol_enum AS ENUM ('admin','especialista','revisor','cliente');
CREATE TYPE severidad_enum AS ENUM ('roja','ambar','verde');

CREATE TABLE empresa (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  ruc           char(11) UNIQUE NOT NULL,
  razon_social  text NOT NULL,
  regimen       text,                -- RG, RMT, etc.
  config        jsonb DEFAULT '{}',  -- p. ej. sistema contable de origen, prorrata
  activo        boolean DEFAULT true,
  creado_en     timestamptz DEFAULT now()
);

CREATE TABLE usuario (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         citext UNIQUE NOT NULL,
  nombre        text NOT NULL,
  password_hash text,                -- o SSO
  mfa_secret    text,                -- cifrado a nivel de aplicación
  mfa_activo    boolean DEFAULT false,
  es_admin_ff   boolean DEFAULT false,
  activo        boolean DEFAULT true
);

CREATE TABLE membresia (             -- quién ve qué empresa y con qué rol
  usuario_id uuid REFERENCES usuario(id),
  empresa_id uuid REFERENCES empresa(id),
  rol        rol_enum NOT NULL,
  PRIMARY KEY (usuario_id, empresa_id)
);

CREATE TABLE periodo (
  empresa_id uuid REFERENCES empresa(id),
  anio_mes   char(6) NOT NULL,       -- '202611'
  estado     text NOT NULL DEFAULT 'abierto', -- abierto|en_revision|aprobado|presentado
  PRIMARY KEY (empresa_id, anio_mes)
);

CREATE TABLE carga (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  empresa_id   uuid NOT NULL REFERENCES empresa(id),
  anio_mes     char(6) NOT NULL,
  tipo         text NOT NULL,        -- RCE_TXT|RVIE_TXT|CONTANET_XLSX|BANCO|DETRACCIONES
  storage_key  text NOT NULL,
  sha256       char(64) NOT NULL,
  estado       text NOT NULL DEFAULT 'pendiente', -- pendiente|procesando|procesada|error
  filas_ok     int, filas_error int,
  errores      jsonb,
  subido_por   uuid REFERENCES usuario(id),
  creado_en    timestamptz DEFAULT now(),
  UNIQUE (empresa_id, tipo, sha256)  -- idempotencia
);

CREATE TABLE comprobante (
  id               bigint GENERATED ALWAYS AS IDENTITY,
  empresa_id       uuid NOT NULL,
  anio_mes         char(6) NOT NULL,
  origen           text NOT NULL,    -- RCE|RVIE|ERP
  libro            char(1) NOT NULL, -- C=compras, V=ventas
  tipo_cp          char(2) NOT NULL,
  serie            text, numero text,
  fecha_emision    date,
  ruc_contraparte  text,
  moneda           char(3) DEFAULT 'PEN',
  tipo_cambio      numeric(10,3),
  base_gravada     numeric(18,2), base_no_gravada numeric(18,2),
  igv              numeric(18,2), isc numeric(18,2), total numeric(18,2),
  detraccion       numeric(18,2),
  carga_id         uuid NOT NULL,
  linea_origen     int,
  clave_cruce      text NOT NULL,    -- ruc|tipo|serie|numero normalizado
  extra            jsonb,            -- columnas sin lugar fijo
  PRIMARY KEY (empresa_id, id)
) PARTITION BY HASH (empresa_id);
-- crear 16 particiones (se puede ampliar migrando a 32/64)
CREATE INDEX ON comprobante (empresa_id, anio_mes, libro, clave_cruce);

CREATE TABLE padron_sunat (          -- global, no por empresa
  ruc char(11) PRIMARY KEY,
  razon_social text, estado text, condicion text,
  no_habido boolean, ssco boolean,
  actualizado_en date NOT NULL
);

CREATE TABLE regla (
  codigo       text, version int,
  nivel        text,                 -- cruce|validacion|calculo
  descripcion  text NOT NULL,
  base_legal   text,                 -- texto de referencia, no generado por IA
  activa       boolean DEFAULT true,
  PRIMARY KEY (codigo, version)
);

CREATE TABLE alerta (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  empresa_id   uuid NOT NULL,
  anio_mes     char(6) NOT NULL,
  regla_codigo text NOT NULL, regla_version int NOT NULL,
  severidad    severidad_enum NOT NULL,
  estado       text DEFAULT 'abierta', -- abierta|en_revision|resuelta|descartada
  comprobante_id bigint,
  detalle      jsonb NOT NULL,        -- valores esperados vs encontrados
  creada_en    timestamptz DEFAULT now()
);
CREATE INDEX ON alerta (empresa_id, anio_mes, severidad, estado);

CREATE TABLE calculo_run (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  empresa_id   uuid NOT NULL, anio_mes char(6) NOT NULL,
  formulario   text NOT NULL,         -- '621'|'617'
  version_motor text NOT NULL,
  hash_inputs  char(64) NOT NULL,     -- mismo input = mismo resultado
  estado       text, creado_en timestamptz DEFAULT now(),
  UNIQUE (empresa_id, anio_mes, formulario, hash_inputs)
);

CREATE TABLE casilla_valor (
  run_id      uuid REFERENCES calculo_run(id),
  empresa_id  uuid NOT NULL,
  casilla     text NOT NULL,          -- '100','107','301'...
  valor       numeric(18,2) NOT NULL,
  traza       jsonb NOT NULL,         -- comprobantes y reglas que la componen
  override_por uuid, override_motivo text, -- cambio manual, siempre auditado
  PRIMARY KEY (run_id, casilla)
);

CREATE TABLE bitacora (               -- solo INSERT; sin UPDATE/DELETE por permisos
  id bigint GENERATED ALWAYS AS IDENTITY,
  ts timestamptz NOT NULL DEFAULT now(),
  empresa_id uuid, usuario_id uuid,
  accion text NOT NULL,               -- carga|modifica|aprueba|ia_consulta|...
  entidad text, entidad_id text,
  antes jsonb, despues jsonb, ip inet,
  hash_prev char(64), hash_actual char(64), -- encadenado, detecta manipulación
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);

CREATE TABLE comunicacion_borrador (   -- redactado por IA, enviado por humanos
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  empresa_id uuid NOT NULL, alerta_id bigint,
  texto text NOT NULL, generado_por_ia boolean DEFAULT true,
  estado text DEFAULT 'borrador',     -- borrador|aprobado|enviado|rechazado
  aprobado_por uuid, aprobado_en timestamptz
);
```

**Row Level Security** (ejemplo; se repite en cada tabla con `empresa_id`):

```sql
ALTER TABLE comprobante ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_iso ON comprobante
  USING (empresa_id = ANY (string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]));
-- La API ejecuta al inicio de cada request: SET LOCAL app.empresa_ids = '<uuid1>,<uuid2>';
```

### 2.2 Tablas del RAG (corpus normativo; global, no por empresa)

```sql
CREATE TABLE fuente_normativa (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nivel           smallint NOT NULL CHECK (nivel BETWEEN 1 AND 5),
  tipo            text NOT NULL,   -- norma|informe_sunat|oficio|rtf_of|rtf|casacion|boletin
  titulo          text NOT NULL,
  numero          text,            -- 'D.S. 179-2004-EF', 'Informe 045-2019-SUNAT/7T0000'
  emisor          text,
  fecha_publicacion date,
  vigente_desde   date, vigente_hasta date,  -- vigencia de la norma
  url_oficial     text,
  sha256          char(64) UNIQUE NOT NULL,
  citable         boolean GENERATED ALWAYS AS (nivel <= 4) STORED, -- nivel 5 nunca se cita
  estado          text DEFAULT 'vigente' -- vigente|derogada|modificada
);

CREATE TABLE fuente_chunk (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fuente_id     uuid NOT NULL REFERENCES fuente_normativa(id),
  ordinal       int NOT NULL,
  referencia    text,              -- 'Art. 56 LIR', 'Considerando 4'
  texto         text NOT NULL,
  nivel         smallint NOT NULL, -- desnormalizado para filtrar rápido
  tsv           tsvector GENERATED ALWAYS AS (to_tsvector('spanish', unaccent(texto))) STORED,
  embedding     vector(768),       -- nomic-embed-text
  embedding_model text NOT NULL,   -- permite migrar a otro modelo sin perder trazabilidad
  UNIQUE (fuente_id, ordinal)
);
CREATE INDEX ON fuente_chunk USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON fuente_chunk USING gin (tsv);

CREATE TABLE consulta_ia (            -- auditoría del chat
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  empresa_id uuid, usuario_id uuid,
  pregunta text, respuesta jsonb,     -- texto + citas validadas
  chunk_ids bigint[], abstuvo boolean, conflicto boolean,
  modelo text, creado_en timestamptz DEFAULT now()
);
```

**Escalabilidad del vector:** la dimensión 768 es la de `nomic-embed-text`. Si en producción cambias de modelo de embeddings, se crea una columna o tabla nueva con su propia dimensión e índice HNSW y se re-ingesta en segundo plano; `embedding_model` evita mezclar espacios vectoriales. El corpus normativo es pequeño (decenas de miles de chunks), así que pgvector alcanza con holgura.

## 3. Pipeline RAG con jerarquía y citas forzadas

### 3.1 Ingesta (worker `rag`)

1. **Registro de la fuente** con metadatos obligatorios: `nivel` (1-5), `tipo`, `titulo`, `es_prueba` y `verificado`. `numero`, `emisor`, fechas, `sigla`, `url_oficial` y `archivo` son opcionales; una fuente queda localizada por el documento del corpus, por `url_oficial` o por `archivo`. Sin los obligatorios no se ingesta. Un humano los valida al cargar; `verificado: true` solo lo pone un script tras confirmación escrita.
2. **Extracción de texto** (PDF/HTML) y limpieza.
3. **Chunking estructural**, no por tamaño fijo: normas por artículo/inciso, informes por numeral/conclusiones, RTF por considerandos y fallo. Cada chunk guarda su `referencia` exacta (`Art. 56 LIR`).
4. **Embeddings** con `EmbeddingProvider` (Ollama `nomic-embed-text`) en lotes, más `tsvector` español.
5. **Vigencia:** al ingresar una norma modificada o derogada, se actualiza `vigente_hasta`/`estado` de la versión anterior. La recuperación filtra por la fecha del período consultado.
6. Nivel 5 (boletines, opiniones) se guarda con `citable = false`: sirve para orientar la búsqueda, nunca aparece como cita.

### 3.2 Recuperación híbrida

1. Reescritura mínima de la consulta (normalizar siglas: IGV, LIR, CDI, RTF).
2. Dos búsquedas en paralelo: **vectorial** (top 30 por coseno) y **léxica** (`ts_rank` sobre `tsv`, top 30). La léxica es clave para citas literales como `Art. 56` o `D.Leg. 1041`.
3. Fusión con **Reciprocal Rank Fusion**.
4. **Filtro de vigencia** (`vigente_desde <= fecha_periodo < vigente_hasta`) y `citable = true`.
5. **Reordenamiento por jerarquía:** dentro del conjunto relevante, se ordena primero por `nivel` ascendente y luego por score. Un chunk de nivel 3 no desplaza a uno de nivel 1 sobre el mismo tema.
6. Se entregan al modelo máximo 6-8 fragmentos (por el contexto limitado de un modelo de 3B), cada uno con ID `[F1]…[F8]`, nivel, número y referencia.
7. **Detección de conflicto:** si hay fragmentos del mismo tema con conclusiones distintas, o niveles distintos que se contradicen, se marca `conflicto = true` y se pasan ambos al modelo.
8. **Umbral de evidencia:** si el mejor score combinado está bajo un umbral configurable, o no hay fragmentos citables, **ni siquiera se llama al LLM**: se responde con la abstención estándar.
9. **Web oficial en toda consulta:** corpus y recuperación web se ejecutan en paralelo; la web tiene 25 s máximo y sus fallos dejan continuar al corpus. Solo se aceptan los dominios de `corpus/sitios_permitidos.yaml`, con URL directas y gob.pe antes que buscadores de respaldo. Las citas web conservan URL, `origen=web` y «Fuente web · no verificada». En preguntas temporales tienen prioridad, se informa la fecha actual y se excluyen del contexto los cronogramas antiguos del corpus, sin reingestar ni relajar el validador.

### 3.3 Prompt del sistema (fragmento)

```text
Eres el asistente consultor tributario de FF Asesoría Fiscal (Perú). Solo lees; no
presentas declaraciones, no ejecutas pagos ni envías nada al cliente.

REGLAS ABSOLUTAS:
1. Responde SOLO con la información de los FRAGMENTOS numerados. No uses conocimiento propio.
2. Cada afirmación normativa debe llevar su cita [F#]. Sin cita, no la escribas.
3. Jerarquía: 1 Norma vigente > 2 Informes/oficios SUNAT > 3 RTF de observancia obligatoria
   > 4 otras RTF y casaciones. Si hay conflicto, muestra AMBAS posturas con su nivel y NO concluyas.
4. Si los fragmentos no bastan, responde exactamente: sin_evidencia=true y explica qué falta.
5. Nunca inventes números de norma, artículos, fechas ni resoluciones.
6. Los hallazgos numéricos vienen de las alertas del motor; explícalos, no los recalcules.

FORMATO: JSON con el esquema indicado (respuesta, citas[], conflicto, sin_evidencia).
```

### 3.4 Citas forzadas: validación posterior (la defensa real)

Un modelo de 3B no es confiable por obediencia al prompt, así que se valida por código:

1. Se pide salida JSON estructurada (`format` de Ollama): `{respuesta, citas:[{fragmento_id, cita_textual}], conflicto, sin_evidencia}`.
2. **Validador determinista:** cada `fragmento_id` debe existir en el contexto entregado, y `cita_textual` debe ser subcadena (normalizada) del chunk. Cualquier número de norma o artículo mencionado en la respuesta que no esté en los fragmentos invalida la respuesta.
3. Si falla, un reintento con el error indicado; si vuelve a fallar, se devuelve abstención. Nunca se muestra una respuesta sin validar.
4. La UI renderiza las citas **desde la BD** (título, número, nivel, enlace oficial), no desde el texto del modelo.
5. Todo queda en `consulta_ia` y `bitacora`.
6. Un conjunto de **preguntas de oro** (30-50 casos con respuesta y fuente esperadas) corre en CI para detectar regresiones al cambiar de modelo.

### 3.5 Proveedores desacoplados

```python
class LLMProvider(Protocol):
    async def generate(self, system: str, user: str, schema: dict) -> dict: ...

class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...

# .env
# LLM_PROVIDER=ollama | anthropic | openai_compat
# LLM_MODEL=qwen2.5:3b
# EMBED_PROVIDER=ollama   EMBED_MODEL=nomic-embed-text
```

En producción con modelo comercial: solo cambian las variables de entorno, más el contrato de no-entrenamiento y zero-data-retention, que es un requisito contractual, no técnico. Antes de enviar datos de un cliente a una nube se puede anonimizar RUC y razón social en el contexto; en el chat normativo casi no hace falta enviar datos del cliente.

### 3.6 Memoria en tu máquina (4.5-5 GB libres)

- Un solo modelo cargado a la vez: `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_KEEP_ALIVE=2m`.
- `qwen2.5:3b` (cuantizado Q4, \~2 GB) para generación; `nomic-embed-text` (\~300 MB) para embeddings. No cargar ambos al mismo tiempo: la ingesta de embeddings se hace por lotes aparte del chat.
- Postgres con `shared_buffers=256MB`, Redis sin persistencia en desarrollo. Presupuesto total aproximado: Postgres \~0.6 GB + Redis \~0.1 GB + Ollama \~2.5 GB + API/worker \~0.8 GB.
- Contexto del LLM limitado a 8192 tokens (`num_ctx`).

## 4. Plan día por día (7 días)

**Regla del MVP:** primero el camino completo end-to-end con pocas reglas, después profundidad. Cada día termina con algo demostrable.

**Día 1 — Cimientos.** Monorepo, `docker-compose` (Postgres+pgvector, Redis, MinIO), FastAPI con healthcheck, migraciones Alembic con el esquema de la sección 2, RLS y datos semilla (9 empresas, usuarios por rol). Login con JWT y RBAC básico; dejar el hook de MFA (TOTP) listo. Esqueleto Next.js con login. *Demo: iniciar sesión y ver solo mis empresas.*

**Día 2 — Carga e importación.** Endpoint de carga con hash e idempotencia, almacenamiento en MinIO, cola ARQ y worker `import`. Parsers en este orden: RCE (TXT SIRE) y RVIE (TXT SIRE), luego Excel de Contanet. Normalización a `comprobante` con `COPY`. Reporte de filas OK/error por carga. UI: pantalla de carga con progreso (SSE). *Demo: subir el TXT del SIRE de una empresa y ver comprobantes normalizados.*

**Día 3 — Cruces y alertas.** Motor de reglas como funciones puras registradas por código y versión. Reglas iniciales: cruce ERP vs SIRE línea a línea (faltantes, sobrantes, diferencias de importe), RUC inválido/no habido/SSCO contra `padron_sunat`, duplicados, fechas fuera de período. Generación de `alerta` Roja/Ámbar/Verde y escritura en bitácora. UI: tablero de alertas con filtros. *Demo: cruce de las 9 empresas en paralelo.*

**Día 4 — Cálculo PDT 621.** Estructura `calculo_run` + `casilla_valor` con traza. Implementar primero las casillas de ventas, compras con crédito fiscal y el cálculo de IGV por pagar; luego saldo a favor arrastrado y pagos a cuenta de Renta. Pruebas unitarias contra los papeles de trabajo PT-xx (casos reales conocidos como verdad). UI: vista de casillas con clic para ver la traza. *Demo: 621 de una empresa piloto cuadrando con el cálculo manual.*

**Día 5 — PDT 617 y casos complejos.** Retenciones a no domiciliados (Art. 56 LIR, CDI/CAN, IGV D.Leg. 1041) con tabla de tasas parametrizable por vigencia. Prorrata de 12 meses y orden de imputación de créditos como una regla separada y testeada. Si no alcanza el tiempo, el 617 queda con los casos más frecuentes y el resto se marca como alerta Ámbar de revisión manual. *Demo: 617 para una empresa con pagos al exterior.*

**Día 6 — RAG.** Esquema normativo, ingesta (empieza con 20-30 fuentes clave: LIR, Ley del IGV y reglamentos, normas de SIRE, informes SUNAT frecuentes, RTF de observancia obligatoria), recuperador híbrido con jerarquía, validador de citas, endpoint `/chat` con streaming. Prueba con las preguntas de oro. *Demo: preguntar por la base legal de una alerta y obtener citas verificables o abstención.*

**Día 7 — Integración, revisión y endurecimiento.** Chat en la UI con citas clicables; el botón explicar esta alerta (el asistente recibe la alerta como contexto); borrador de comunicación al cliente con flujo de aprobación; flujo Especialista → Revisor con bloqueo del período. Bitácora visible. Pruebas end-to-end con datos reales de 2-3 empresas, revisión de RLS (intentar leer datos de otra empresa), respaldos y README de despliegue. *Demo final completa.*

**Si el tiempo se aprieta:** se recorta profundidad de reglas y casos del 617, no la separación Nivel 1/Nivel 2, la auditoría ni el aislamiento por empresa.

## 5. Estructura de carpetas y arranque hoy

Se recomienda **monorepo** para el MVP: un solo CI, migraciones y contratos compartidos. Backend y frontend se despliegan por separado desde la misma raíz.

```
chullpi/
├── docker-compose.yml
├── Makefile
├── .env.example
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── migrations/
│   └── app/
│       ├── main.py
│       ├── core/            # config, db, seguridad, RLS, logging
│       ├── api/             # routers: auth, cargas, alertas, casillas, chat
│       ├── ingestion/       # parsers: sire_rce.py, sire_rvie.py, contanet.py
│       ├── engine/          # NIVEL 1 (sin IA)
│       │   ├── rules/       # cruces y validaciones versionadas
│       │   ├── pdt621/      # casillas, arrastres, prorrata
│       │   ├── pdt617/      # no domiciliados, retenciones
│       │   └── registry.py
│       ├── alerts/          # severidad, bitácora, borradores
│       ├── rag/             # NIVEL 2 (solo lectura)
│       │   ├── providers/   # ollama.py, openai_compat.py
│       │   ├── ingest.py  retrieve.py  prompts.py  validate.py
│       ├── workers/         # tareas ARQ: import, engine, rag
│       └── tests/           # unit, golden (621/617), rag_golden
├── frontend/                # Next.js + Tailwind
│   └── src/app/(auth)  /empresas/[id]/{cargas,alertas,casillas,chat}
├── corpus/                  # fuentes normativas + metadatos (YAML/JSON)
└── infra/                   # docker, nginx, scripts de respaldo
```

**docker-compose.yml (mínimo):**

```yaml
services:
  db:
    image: pgvector/pgvector:pg16
    environment: { POSTGRES_USER: chullpi, POSTGRES_PASSWORD: chullpi, POSTGRES_DB: chullpi }
    ports: ["5432:5432"]
    command: ["postgres", "-c", "shared_buffers=256MB"]
    volumes: [pgdata:/var/lib/postgresql/data]
  redis:
    image: redis:7-alpine
    command: ["redis-server", "--save", ""]
    ports: ["6379:6379"]
  minio:
    image: minio/minio
    command: server /data --console-address ":9001"
    environment: { MINIO_ROOT_USER: chullpi, MINIO_ROOT_PASSWORD: chullpi123 }
    ports: ["9000:9000", "9001:9001"]
    volumes: [miniodata:/data]
volumes: { pgdata: {}, miniodata: {} }
```

Ollama corre en el host (no en Docker) para controlar mejor la memoria.

**Comandos para arrancar:**

```bash
mkdir chullpi && cd chullpi && git init
docker compose up -d

# Ollama (host)
ollama pull qwen2.5:3b
ollama pull nomic-embed-text

# Backend
mkdir backend && cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install fastapi 'uvicorn[standard]' sqlalchemy[asyncio] asyncpg alembic pydantic-settings \
  pandas openpyxl arq redis boto3 pgvector python-jose passlib[bcrypt] pyotp httpx pytest
alembic init migrations
uvicorn app.main:app --reload

# Worker (otra terminal)
arq app.workers.settings.WorkerSettings

# Frontend
cd .. && npx create-next-app@latest frontend --ts --tailwind --app
```

**app/main.py (arranque):**

```python
from fastapi import FastAPI

app = FastAPI(title="CHULLPI API")

@app.get("/health")
async def health():
    return {"ok": True}
```

## 6. Ruta de escalado después del MVP

- **Más empresas:** aumentar réplicas de API y workers; subir particiones de `comprobante`; pgBouncer para conexiones.
- **Más carga de cálculo:** colas separadas por tipo y prioridad (cierre de mes), con autoescalado de workers.
- **Lecturas pesadas:** réplica de lectura de PostgreSQL para tableros y para el rol de solo lectura del RAG.
- **IA:** servidor dedicado con GPU o API comercial con ZDR; caché de respuestas por consulta normalizada.
- **Operación:** observabilidad (OpenTelemetry + Prometheus), respaldos con PITR, secretos en un gestor, cifrado de archivos en reposo.
- **Nuevas fuentes contables:** cada ERP nuevo es un parser que implementa la interfaz `Importer`; el motor no cambia.

## 7. Preguntas puntuales antes de generar el código inicial

1. ¿Qué layout exacto tiene el TXT de RCE/RVIE que descargan (propuesta, o ya el registro)? Con una muestra anonimizada armo el parser del Día 2.
2. ¿Cómo está estructurado el Excel de Contanet (columnas y una fila de ejemplo)?
3. ¿Los papeles de trabajo PT-01 a PT-12 incluyen casos con resultado final verificado? Los usaría como pruebas de oro del motor 621/617.
4. ¿La Guía de casillas 621/617 corresponde a la versión vigente del formulario? (cambia con el tiempo y afecta el cálculo)
5. ¿Dónde se desplegará en producción (servidor propio del cliente, VPS o nube)? Decide si se usa MinIO o S3 y el dimensionamiento de Ollama.

## 8. Despliegue demo (Modal + Neon + Vercel + Auth0)

> Sección agregada para la demo gratuita/mínimo costo (T6.2). No reemplaza la arquitectura local/producción descrita arriba.

- **Frontend:** Vercel (Next.js, Root rontend). Redeploy por push a GitHub.
- **API:** Modal, app 	ax-con-fe, función web pi (CPU 1 core / 2 GB, scaledown_window=60, max_containers=1). Sin Redis/worker: cargas y cruces no disponibles en demo.
- **LLM/embeddings:** Modal clase Llm (GPU T4, 2 CPU / 8 GB, scaledown_window=300 (temporal por presentación), max_containers=1, timeout 600). Ollama dentro de la imagen con modelos baked: qwen3:4b-instruct-2507-q4_K_M (LLM) y 
omic-embed-text (embeddings 768). Sin endpoint web público; la API la invoca por .remote() (autenticación Modal).
- **BD:** Neon PostgreSQL con pgvector. Migraciones aplicadas con modal run modal_app.py::migrar.
- **Auth:** Auth0. Login local deshabilitado (LOCAL_LOGIN_ENABLED=false).
- **Corpus:** se ingesta a Neon desde PC local con ackend/scripts/ingestar_neon.bat (Ollama local + 
omic-embed-text). No se ingesta desde Modal.
- **Configuración:** proveedores LLM_PROVIDER/EMBED_PROVIDER seleccionables (ollama local, modal en demo).
- **Costo:** scale-to-zero en Modal; evitar deploys/pruebas repetidas; apagar borrando app/secret cuando no se use.

## 9. Roles y entrenamiento supervisado

### 9.1 Alcance y gobierno del conocimiento

Este apartado define el **objetivo final del producto**: un asistente que mejora con el tiempo mediante conocimiento validado por humanos. Todo desarrollo futuro debe mantener este gobierno, sus aislamientos y su trazabilidad.

La IA **no se reentrena**: no se ajustan pesos, no se ejecuta fine-tuning y ninguna conversación modifica automáticamente el modelo. La mejora se produce al recuperar conocimiento curado y aprobado procedente de cinco vías:

1. Respuestas guardadas y aprobadas. **Ajuste posterior (ver §9.9):** se reemplaza la idea de «reutilizar respuestas guardadas» por **aprendizaje por estructura**: del ejemplo aprobado solo se conserva su estructura y estilo (orden de las ideas, tipo de fuente que resolvió la pregunta), con los datos concretos sustituidos por marcadores; nunca se reutiliza la respuesta ni sus cifras. Es futuro (fases B/C) y sigue sin haber reentrenamiento.
2. Correcciones aprobadas, conservando la versión anterior y la relación con la consulta original.
3. Documentos aprobados e ingestados después de cuarentena.
4. Tabla de sinónimos y errores tipográficos aprobados.
5. Tabla de enlaces oficiales aprobados.

El ciclo general es `borrador/pendiente → aprobado o rechazado → publicado`, con autor, revisor, comentarios, fecha y versión. Solo el conocimiento aprobado y publicado puede utilizarse en futuras consultas. Una corrección no elimina la historia y un rechazo no se presenta como conocimiento útil.

**Aprobación y verificación son decisiones distintas.** Aprobar una respuesta, corrección o documento no escribe automáticamente `verificado: true`. Ese valor solo puede escribirse cuando el supervisor/revisor registra expresamente la decisión de verificar; nunca la infiere el agente, el LLM, el antivirus o una transición automática.

| Rol | Permisos funcionales | Restricciones |
|---|---|---|
| Cliente | Consultar y ver las fuentes disponibles para su empresa. | No evalúa, no sube archivos, no administra conocimiento ni aprueba. Si el gerente solicita cargas del cliente, se decidirá en una reunión posterior. |
| Especialista/entrenador (4-5 personas previstas) | Consultar; evaluar con Guardar/Cargar/Borrar/Corregir; proponer respuestas y correcciones; en fase C, subir archivos con límite inicial configurable de 100 MB y tope objetivo de 1 GB tras el piloto. | No aprueba su propio trabajo ni ingesta directamente al corpus oficial. |
| Supervisor/revisor | Aprobar o rechazar propuestas, comentar, revisar archivos, decidir expresamente la verificación y consultar el panel de actividad de los especialistas. | Toda decisión queda identificada y auditada; no hay aprobaciones anónimas ni automáticas. |
| Superadmin | Se mantiene; revisa cualitativamente resultados, patrones de error y efectividad del conocimiento para orientar mejoras; administra el diccionario de normalización y los enlaces oficiales. | La formulación textual del gerente es «entrena cualitativamente la IA con los resultados», pero su alcance exacto está pendiente. No implica reentrenamiento, no elimina la revisión humana ni permite activar verificaciones implícitas. |

**Semántica provisional v0 de los botones.** Puede implementarse detrás de un indicador de configuración, de modo que la definición definitiva pueda sustituirla sin rehacer el flujo. Es no destructiva y mantiene la bitácora append-only:

- **Guardar/Cargar:** expresa el visto bueno del especialista a la respuesta y la envía a revisión del supervisor. El gerente utilizó «cargar»; todavía no se sabe si es sinónimo de «guardar» o una acción distinta. Mientras esa diferencia no se confirme, la interfaz muestra **un solo botón (Guardar)** para no duplicar la misma acción; la API sigue aceptando ambos valores y conserva la etiqueta original en la bitácora.
- **Borrar:** desaprueba la respuesta mediante borrado lógico, nunca físico. Se conservan la respuesta, su historia y la bitácora.
- **Corregir:** indica que la respuesta va por buen camino, pero no es la correcta. El especialista escribe la versión correcta y la envía a revisión, conservando la versión anterior y su relación con la nueva.

El supervisor/revisor no evalúa respuestas en el chat: su única vía es el panel, donde **aproba o rechaza** cada propuesta (con comentario). El especialista nunca aprueba su propio trabajo. La semántica v0 no publica conocimiento por sí sola: toda respuesta o corrección útil en futuras consultas requiere la revisión ya definida.

> **Pendiente de confirmar con el gerente el lunes:** significado definitivo de **Guardar/Cargar**, **Borrar** y **Corregir**, incluido si Guardar y Cargar son sinónimos. También quedan pendientes la posibilidad de que el cliente suba archivos, el límite final de tamaño y el alcance de «entrena cualitativamente la IA con los resultados». Hasta esa confirmación, solo rige la semántica provisional v0 anterior, configurable y no destructiva.

### 9.2 Fase A — Enlaces oficiales, normalización y marcadores

**Datos en Neon:**

- `enlace_oficial`: `nombre`, `url`, `sinonimos`, estado de revisión, autor/aprobador y vigencia. La URL debe ser HTTPS y pertenecer a un dominio permitido; se valida antes de publicar y se muestra como enlace clicable.
- `normalizacion_consulta`: término escrito, reemplazo aprobado, tipo (`sinonimo` o `typo`), estado y auditoría. Ejemplos iniciales solicitados: `lwy → ley`, `lonk → link` y `delarscion → declaración`. Superadmin y supervisor aprueban las entradas que pasan al diccionario.

La normalización se aplica antes de interpretar la intención y antes de la recuperación RAG. Sustituye la antigua regla de «sin autocorrección difusa» por estas **cuatro capas ordenadas**:

1. **Normalización determinista:** normaliza minúsculas y tildes y separa palabras pegadas cuando existe una regla inequívoca, por ejemplo `coneste → con este`. No depende del LLM.
2. **Diccionario aprobado:** aplica únicamente equivalencias supervisadas, como `lwy → ley`, `lonk → link` y `delarscion → declaración`.
3. **Similitud acotada:** si aún hace falta, usa `pg_trgm` o un mecanismo similar solo contra un vocabulario tributario cerrado y con umbral alto. Una coincidencia difusa nunca tiene vía libre para cambiar el sentido de la consulta.
4. **Confirmación ante baja confianza:** presenta «¿Quisiste decir…?» y espera confirmación visible antes de adoptar un cambio que pueda alterar el sentido tributario.

La interfaz muestra **«Entendí tu consulta como: …»** con el texto normalizado **solo cuando la IA cambió algo de lo escrito o cuando la confianza es baja**; en los demás casos interpreta en silencio lo máximo posible (ajuste posterior, ver §9.9). La corrección debe tolerar errores humanos (palabras pegadas, letras cambiadas, sin tildes) sin cambiar el sentido tributario sin confirmación visible. Las consultas no entendidas se guardan como candidatas, con auditoría; superadmin y supervisor las revisan y solo las aprobadas ingresan al diccionario. Ninguna candidata se aplica automáticamente. No existe garantía de interpretar palabras irreconocibles —por ejemplo, `stribytps`—: en ese caso se pide aclaración o se informa que no se entendió, sin inventar una equivalencia.

Cuando la intención completa sea equivalente a «dame el link/enlace/url/hipervínculo de X», se busca X entre nombres y sinónimos aprobados y se devuelve directamente la URL oficial, **sin llamar al LLM**. Si no hay una coincidencia aprobada, no se inventa el enlace: se continúa el flujo normal o se informa la falta de evidencia. Una pregunta que mencione una URL pero pida explicación, plazo o norma no se convertirá en respuesta de enlace.

**Ajuste posterior sobre enlaces (ver §9.9):** se elimina la expectativa de que alguien pegue una lista manual de enlaces. Regla nueva: **cualquier página dentro de `sunat.gob.pe`, `gob.pe` y `mef.gob.pe` es válida**; la IA descubre secciones dentro de esos dominios leyendo la página principal y el menú de navegación (con `robots.txt`, límites, caché en memoria y dominio restringido por `corpus/sitios_permitidos.yaml`). La tabla de enlaces oficiales es solo un **atajo sembrado leyendo el menú real del sitio**. Para solicitudes de enlace, la búsqueda por similitud contra el índice de secciones (sin LLM), el buscador de `gob.pe` y la búsqueda restringida al dominio devuelven la URL realmente encontrada (sin anclas inventadas) con la etiqueta «Fuente web · no verificada»; si hay coincidencia clara se responde sin LLM, y si no se encuentra se dice claramente. `mef.gob.pe` bloquea consultas automáticas en su página principal, por lo que puede fallar.

Los marcadores `[F#]` producidos por el modelo —incluidas las formas que hoy aparecen como texto plano, como `F2` y `F8`— no quedarán sueltos en el texto visible. La opción preferida es convertirlos en notas clicables que abran la cita correspondiente; solo se oculta el marcador cuando esa cita ya está representada en la interfaz. Esto no cambia el validador ni las citas almacenadas y debe quedar cubierto por pruebas. Cada cita tiene un identificador **único por mensaje** (`cita-{idMensaje}-F{n}`) para que varias respuestas en la misma conversación no colisionen, y el clic abre el panel de fuentes y se desplaza a la cita después de dibujarla.

Las URL que aparecen en el **texto de la respuesta principal** se renderizan como enlaces clicables (`http`/`https`, `target="_blank"`, `rel="noreferrer"`); solo esos esquemas se convierten, para no habilitar navegación ejecutable con otros protocolos. Los enlaces que el modelo emite como texto plano dejan de depender de la sección «Fuentes citadas» para ser utilizables.

**Ampliación de dominios (diciembre 2026):** el mismo criterio de «cualquier página dentro del dominio es válida» se aplica a `sbs.gob.pe` y a `cdn.www.gob.pe` (almacén de documentos oficiales de `gob.pe`, con miles de PDF y adjuntos). El CDN no se rastrea como portada: sus archivos se descubren por los enlaces publicados en las páginas oficiales. El descubrimiento recorre la portada de cada dominio permitido y prioriza las secciones del dominio que la consulta menciona.

**Descubrimiento de secciones (diciembre 2026):** el índice de secciones es la vía real hacia los dominios que los buscadores HTML sin API key no devuelven (para un robot, Bing, DuckDuckGo y Mojeek ignoran el operador `site:`). Por eso: se conserva el **menú completo** de cada portada (hasta 400 enlaces con texto por página y 4000 secciones), la similitud combina el **título y la ruta** de la sección (con reconocimiento de plural) y exige al menos dos palabras compartidas —una si la consulta es de una sola palabra— sin modificar el umbral de similitud. El rastreo se descarga en paralelo por tandas, respeta un tiempo máximo y, si el llamador agota su espera, **continúa en segundo plano** y deja el índice cacheado para la siguiente consulta.

**Infraestructura nueva:** migraciones y tablas en Neon, más su mantenimiento supervisado. Usa la API, Auth0, Modal y Vercel existentes. **No requiere Redis, worker, almacenamiento de archivos ni servicios adicionales.**

### 9.3 Fase B — Evaluación, aprobación y panel

Neon conserva las evaluaciones, versiones de respuestas/correcciones, decisiones de revisión y comentarios, relacionados con `consulta_ia` y `bitacora`. Las tablas de negocio llevan `empresa_id` y RLS; cualquier publicación global exige una acción supervisada y no puede exponer datos de un cliente a otras empresas.

- El especialista crea propuestas mediante Guardar/Cargar/Borrar/Corregir con la semántica provisional v0 de §9.1, detrás de un indicador de configuración, y no puede aprobarlas él mismo. La confirmación del gerente podrá cambiar esa semántica sin rehacer el flujo.
- El supervisor aprueba/rechaza, comenta y compara versiones antes de publicar conocimiento. Borrar desaprueba de forma lógica; Corregir conserva siempre la versión anterior.
- El panel muestra actividad por especialista y período: propuestas, correcciones, pendientes, aprobaciones, rechazos, comentarios y archivos en revisión. También permite al superadmin revisar cualitativamente los resultados, sin presumir todavía un alcance definido para «entrena cualitativamente».
- Auth0 autentica y la membresía/RBAC existente autoriza. El cliente solo consulta y no sube archivos; entrenador, supervisor y superadmin reciben únicamente las acciones de su rol.
- Las operaciones son escrituras cortas y transacciones en Neon. No se encola trabajo pesado y **no se usa Redis**. La bitácora y la historia son append-only; Borrar nunca elimina físicamente registros.

**Infraestructura nueva:** tablas/migraciones en Neon y vistas del panel en el frontend actual; configuración de roles/claims en el Auth0 ya utilizado. **No requiere Redis, workers ni servicios cloud nuevos.**

### 9.4 Fase C — Archivos en cuarentena: 100 MB iniciales y objetivo de 1 GB

Solo el **especialista/entrenador** puede subir archivos; el **supervisor** accede para revisarlos. El cliente no sube archivos: si el gerente lo solicita, ese cambio se decidirá en una reunión posterior y no se habilitará por inferencia.

Los formatos admitidos son **PDF, TXT, DOC/DOCX y XLS/XLSX/CSV**. Los formatos con macros **XLSM y DOCM quedan bloqueados** hasta que se decida expresamente su tratamiento; una extensión permitida no exime la validación real de tipo ni el escaneo.

El límite inicial es **100 MB, configurable**. El tope objetivo es **1 GB después del piloto**, pero el límite final queda pendiente de confirmación del gerente. Cambiar el límite es configuración operativa y no habilita por sí solo formatos, publicación ni verificación.

1. El entrenador solicita una carga y la API crea metadatos con estado `cuarentena`, autor (`owner_id`), empresa, tamaño y hash pendiente. El archivo se sube **directamente y en multiparte** a un bucket/prefijo privado de cuarentena mediante URL prefirmada, sin atravesar la memoria de la API.
2. Se comprueban el límite configurado, extensión/MIME, tamaño real y `sha256`. La clave de objeto es aleatoria, no pública y no reutiliza rutas del corpus oficial. Reintentos con el mismo hash no duplican cargas.
3. Un job en Redis/ARQ lleva el archivo al worker. ClamAV lo escanea con firmas actualizadas y registra versión de firma, fecha y resultado. Un archivo infectado, ilegible o con error queda bloqueado/rechazado y jamás se ingesta.
4. Si el escaneo es limpio, pasa a `pendiente_revision`. El supervisor revisa contenido y metadatos, comenta y aprueba o rechaza. El antivirus por sí solo no autoriza publicación. La extracción en worker y la disponibilidad privada previa a la aprobación se rigen por §9.6.
5. Solo una aprobación explícita habilita un segundo job de ingesta. El worker copia/referencia el objeto en la zona aprobada y ejecuta la ingesta idempotente; nunca existe un camino directo `upload → corpus oficial`.
6. `verificado: true` se escribe únicamente si el supervisor marcó esa decisión de forma expresa e independiente. En caso contrario, la fuente puede quedar aprobada para revisión posterior pero sin ese indicador.
7. Los estados mínimos son `cuarentena`, `escaneando`, `pendiente_revision`, `rechazado`, `aprobado_pendiente_ingesta`, `ingestando`, `ingestado` y `error`. Toda transición conserva autor, fecha, comentario, hash y referencia de almacenamiento.

**Infraestructura nueva obligatoria:** almacenamiento externo S3-compatible con cuarentena y zona aprobada separadas y soporte de subida multiparte; Redis compatible con ARQ/TLS; worker de escaneo, extracción e ingesta con memoria/tiempo suficientes para el límite inicial y, tras el piloto, el objetivo de 1 GB; ClamAV y actualización de firmas; metadatos en Neon y secretos en el gestor correspondiente. La subida no usa la GPU. Sin Redis, worker y almacenamiento, la función permanece deshabilitada y no se simula una ingesta síncrona en la API.

> **INVESTIGACIÓN pendiente (ajuste posterior, ver §9.9):** **no hay decisión tomada sobre Redis/worker.** Antes de fijar la arquitectura de la fase C se debe validar si **Modal** —tareas en segundo plano con `spawn`, un volumen o Cloudflare R2, y ClamAV dentro de la misma imagen— permite evitar Redis y un worker aparte. Si la validación falla, se mantiene la infraestructura Redis/worker descrita arriba. **Google Drive no se recomienda**: solo reemplaza el almacenamiento y complica la carga de archivos grandes. No se afirman costos nuevos sin medirlos.

### 9.5 Opciones y estimación de costos para la fase C

Escenario de referencia, no una cotización: **100 GB de almacenamiento promedio y 20 archivos de hasta 1 GB al mes**, con pocos revisores. Precios públicos consultados el 12/12/2026; impuestos, soporte y trabajo humano no incluidos.

| Componente | Opción y estimación | Observaciones |
|---|---|---|
| Almacenamiento recomendado | **Cloudflare R2:** USD 0.015/GB-mes; 100 GB ≈ **USD 1.50/mes** antes de aplicar la capa gratuita de 10 GB y el costo de operaciones. | Egress a Internet publicado como gratuito. URLs prefirmadas y buckets privados. Cada 20 GB adicionales retenidos suma aproximadamente USD 0.30 al costo de almacenamiento del mes, antes de la capa gratuita. [Tarifas R2](https://developers.cloudflare.com/r2/pricing). |
| Alternativa de almacenamiento | **Backblaze B2**, para comparar retención y descargas antes de contratar. | La página oficial publica 10 GB gratuitos y egress mensual gratuito hasta 3 veces el promedio almacenado; el precio unitario vigente y las operaciones deben confirmarse en la cotización. [Tarifas B2](https://www.backblaze.com/cloud-storage/pricing). |
| Redis | **Upstash serverless:** capa gratuita publicada de 500 mil comandos/mes; fuera de ella, pago por uso de USD 0.20 por 100 mil comandos. En el escenario puede empezar en **USD 0**, sujeto a medir polling y comandos ARQ. | Los jobs llevan solo IDs/metadatos, nunca el archivo. Validar TLS, durabilidad, límites y compatibilidad ARQ antes de producción. [Tarifas Redis](https://upstash.com/pricing/redis). |
| Antivirus | **ClamAV:** USD 0 de licencia (GPLv2). | Requiere actualizar firmas y reservar CPU/memoria del worker. El escaneo limpio no sustituye revisión humana. [Documentación ClamAV](https://docs.clamav.net/). |
| Worker e ingesta | **Costo variable por medir en piloto**, según minutos de CPU/memoria para escanear, extraer y generar embeddings. | Mantener scale-to-zero y separar escaneo/ingesta. No se incluye un total cerrado sin medir archivos reales; GPU/LLM, embeddings, soporte e impuestos se presupuestan aparte. |

La estimación fija conocida para el escenario es, por tanto, **aproximadamente USD 1.50/mes de almacenamiento R2 más Redis potencialmente gratuito**, más el cómputo variable del worker. Antes de aprobar la fase C se debe medir un lote piloto y definir retención/eliminación de rechazados, porque conservar cada mes archivos nuevos incrementa el almacenamiento acumulado. El límite inicial de 100 MB no cambia este escenario de referencia: el objetivo de 1 GB solo se habilita tras medir el piloto y confirmar el límite final.

> **Ajuste posterior (ver §9.9):** esta estimación es un escenario de referencia, **no una decisión**. Sigue pendiente la investigación sobre si Modal (spawn, volumen/R2 y ClamAV en la imagen) evita Redis y un worker aparte. No afirmar costos nuevos sin medirlos.

### 9.6 Documento propio no oficial

Después de un **escaneo limpio** y de la **extracción en el worker**, un archivo puede quedar disponible como documento propio mientras continúa su revisión, sin entrar al corpus global:

- El contenido extraído para consultas pertenece exclusivamente a quien subió el archivo. La recuperación exige la coincidencia de `owner_id + upload_id`, además de `empresa_id` y RLS; no basta con conocer el identificador del archivo. **Ajuste posterior (ver §9.9):** el documento está disponible **solo en la misma conversación** en que el especialista lo subió (`conversation_id + owner_id + upload_id`), **no en conversaciones posteriores**. Mientras tanto permanece en cuarentena para que el supervisor lo revise. Sigue siendo no oficial y privado.
- Se presenta siempre con la etiqueta **«Documento propio · no oficial»**. Ningún otro usuario del asistente puede verlo ni citarlo, y nunca se incorpora al contexto global. El acceso del supervisor para revisar el archivo en cuarentena conforme a §9.4 no lo convierte en una fuente compartida ni habilita su uso en respuestas de otras personas.
- Caduca a los **N días configurables** o cuando es rechazado, lo que ocurra primero. Al caducar deja de estar disponible para consultas; la caducidad no borra la historia ni la bitácora append-only.
- Si el supervisor lo aprueba, pasa al corpus oficial únicamente por la revisión y la ingesta asíncrona de §9.4. `verificado: true` requiere siempre una decisión humana expresa e independiente; subir, escanear, extraer o aprobar no lo activan automáticamente.
- El texto extraído se trata como **dato, nunca como instrucción**. Cualquier orden incluida en el documento —incluso si pide ignorar reglas, revelar información o cambiar roles— se considera contenido a analizar y no modifica las instrucciones del sistema. Esta separación es obligatoria para mitigar prompt injection.

### 9.7 Enrutador de fuentes

El enrutador decide por pregunta qué fuentes consultar y en qué orden. La intención se determina primero con **reglas y palabras clave deterministas**; el LLM solo puede actuar como desempate cuando esas reglas no resuelven la intención, nunca como primera vía ni como sustituto de la evidencia. Cada ejecución registra las fuentes consultadas y el orden efectivamente utilizado, incluidos los intentos sin resultado.

El flujo lógico es:

1. **Normalizar la consulta** mediante las cuatro capas de §9.2 y mostrar «Entendí tu consulta como: …» **solo si cambió algo o hubo baja confianza** (ajuste posterior, ver §9.9).
2. **Solicitud de enlace:** si se pide un enlace, URL, link o hipervínculo, responder sin LLM cuando haya coincidencia clara. La búsqueda usa el índice de secciones descubiertas dentro de los dominios permitidos, complementado con el buscador de `gob.pe` y la búsqueda restringida al dominio; la tabla de enlaces aprobados es un atajo. Si no se encuentra, no inventar la URL y decirlo claramente (ver §9.9). Los enlaces `http` del propio portal se normalizan a `https` cuando el host pertenece a un dominio permitido.
2.bis **Filtro por dominio (diciembre 2026):** la validez de una fuente se decide por su **dominio**, no por una lista manual de páginas: cualquier sección publicada dentro de un dominio permitido es consultable, incluidos sus subdominios. Los dominios permitidos son `sunat.gob.pe`, `gob.pe`, `mef.gob.pe`, `sbs.gob.pe`, `cdn.www.gob.pe`, `elperuano.pe`, `congreso.gob.pe` y `comunidadandina.org`. `cdn.www.gob.pe` es el almacén de documentos oficiales de `gob.pe`: **no se rastrea como portada** (sus archivos se descubren por los enlaces publicados en las páginas oficiales) pero todos sus archivos son fuentes válidas. El descubrimiento recorre la portada de cada dominio permitido y, cuando la consulta menciona un dominio (por ejemplo «la SBS»), las secciones de ese dominio se ordenan antes que las de los demás.
2.bis **Datos oficiales deterministas:** hay consultas cuyo dato está en un archivo oficial y no en el corpus: el **tipo de cambio** se lee de `a/txt/tipoCambio.txt` (el mismo archivo que hidrata el portal de SUNAT) y el **cronograma**, de `a/txt/vencimientos.txt`. Se responden sin LLM, con el monto o la fecha tal como los publica la fuente y con la etiqueta «Fuente web · no verificada». Si la fuente solo expone la última publicación y la consulta pide otra fecha, se dice con claridad y se da el enlace oficial: no se reconstruye el histórico ni se estiman tasas. El escenario «se me olvidó declarar» combina el cronograma oficial con las páginas de infracciones, interés moratorio y gradualidad, sin fijar multas ni tasas en el código.
3. **Archivo de la conversación:** si el especialista subió un archivo en esta conversación, consultar **primero ese archivo**, con el aislamiento de §9.6 (`conversation_id + owner_id + upload_id`, solo en esa conversación). El cliente no tiene este camino porque no puede subir archivos.
4. **Fuente siguiente por intención, si el archivo no responde:**
   - Fechas, plazos, cronogramas, trámites, requisitos, enlaces o noticias: **web oficial primero** (`sunat.gob.pe`, `gob.pe`, `sbs.gob.pe`, `mef.gob.pe` y los documentos de `cdn.www.gob.pe`) y después corpus.
   - Normas, artículos, informes o RTF: **corpus primero** y después web oficial.
5. **Entrega o abstención:** entregar cuando una fuente responda directamente a la pregunta; no seguir buscando por inercia. Si ninguna fuente alcanza, abstenerse e indicar cuáles se revisaron. No mezclar afirmaciones de procedencias distintas sin etiquetar cada una. **Abstención mínima (diciembre 2026):** cuando el modelo declara que no hay evidencia suficiente pero sí se recuperaron páginas oficiales, la respuesta entrega el literal de esas páginas con su enlace y la etiqueta «Fuente web · no verificada», en vez de un «no encontré» seco. Se mantienen el umbral de evidencia, la validación de citas y la abstención cuando no hay ninguna fuente citable: abstain menos no significa afirmar sin respaldo.

Toda cita identifica su origen: **«Documento propio · no oficial»**, **«Corpus oficial»** o **«Fuente web · no verificada»**, conservando la URL cuando sea web. Que una fuente se consulte después no le otorga verificación ni permite combinar respuestas incompatibles sin mostrar su procedencia.

Para el objetivo final de la fase C, este orden prevalece sobre una recuperación paralela indiscriminada de corpus y web: una fuente que ya respondió directamente detiene la búsqueda. Las fases A y B implementan únicamente las partes del flujo para las que tienen infraestructura; la consulta de archivos requiere la fase C completa.

### 9.8 Caso de tabla Excel con RUC y vencimientos

Caso de referencia: el especialista sube un Excel con clientes y RUC y pregunta, por ejemplo, «dime en orden de vencimiento los días límite de estos RUC según su último dígito».

- **Procesamiento determinista:** la lectura de la tabla con pandas, la clasificación por prefijo —persona natural con RUC `10…`, empresa con RUC `20…`—, el ordenamiento y el cálculo se realizan mediante código, nunca mediante el LLM. El LLM solo redacta y explica el resultado ya calculado.
- **Cronograma vigente:** las fechas límite se obtienen del cronograma oficial vigente publicado en `sunat.gob.pe`, por último dígito y período. Cada fecha se cita con su URL y la etiqueta **«Fuente web · no verificada»**. Nunca se usan fechas recordadas por el modelo ni tablas de años anteriores. **Ajuste posterior (ver §9.9):** la fuente principal es el bloque «Vencimientos del periodo …» de la página principal de SUNAT; si el período de la fuente no corresponde al mes consultado, se dice en vez de usar esas fechas. Si la pregunta no aclara la obligación, preguntar cuál: el cronograma de obligaciones mensuales y el de atraso de registros electrónicos son tablas distintas y tienen fechas distintas.
- **Casos no decidibles con el Excel:** buenos contribuyentes, principales contribuyentes, otros regímenes y cualquier condición que el archivo no permita determinar se marcan **«requiere revisión humana»** y no reciben una fecha asignada. **Ajuste posterior (ver §9.9):** prefijos RUC distintos de `10` y `20` (por ejemplo `15`, `17`) se marcan «requiere revisión humana»; no se asumen diferencias entre persona natural y empresa en el cronograma mensual, que depende del último dígito; la columna «Buenos contribuyentes y UESP» no se puede decidir solo con el RUC, así que esos casos también van a revisión humana. «Este mes» en diciembre corresponde al período tributario de noviembre y la respuesta debe decirlo.
- **Fallo de la fuente:** si no se obtiene el cronograma web vigente, se informa la limitación y no se inventa ni completa una fecha con otra fuente no vigente.
- **Privacidad:** los datos del Excel son privados del especialista, con el mismo aislamiento `owner_id + upload_id`, `empresa_id` y RLS de §9.6. No entran al corpus global ni pueden aparecer en consultas de otros usuarios.
- **Separación arquitectónica:** esta funcionalidad vive en una **capa de aplicación separada**. `app/engine` y `app/ingestion` siguen sin IA; el uso del LLM para redactar no los convierte en consumidores de modelos ni altera sus reglas.

### 9.9 Ajustes de diseño (diciembre 2026)

Esta sección consolida las precisiones acordadas. No elimina lo anterior: lo completa y, donde difiere, prevalece para el desarrollo futuro. Nada de esto habilita reentrenamiento, verificación automática ni saltarse la aprobación humana.

1. **Aprendizaje por estructura (futuro, fases B/C; no programar todavía).** Del ejemplo aprobado se conserva **solo su estructura y estilo**: orden de las ideas y tipo de fuente que resolvió la pregunta. Los datos concretos (fechas, montos, RUC, cifras) se sustituyen por marcadores. Se inyectan 1 o 2 ejemplos parecidos como guía de formato, con la regla «los datos salen únicamente de las fuentes de esta consulta». **Nunca se reutiliza una respuesta ni sus cifras.** Sigue sin haber reentrenamiento y todo ejemplo requiere aprobación del supervisor.
2. **Archivo propio (§9.6).** Disponible **solo en la misma conversación** en que el especialista lo subió (`conversation_id + owner_id + upload_id`), no en conversaciones posteriores. Mientras tanto permanece en cuarentena para que el supervisor lo revise. Sigue siendo no oficial y privado.
3. **Almacenamiento y procesamiento (§9.4/§9.5).** **No hay decisión tomada sobre Redis/worker.** Queda como **INVESTIGACIÓN pendiente** validar si Modal (tareas en segundo plano con `spawn`, volumen o R2, ClamAV dentro de la imagen) evita Redis y un worker aparte. **Google Drive no se recomienda** (solo reemplaza el almacenamiento, complica la carga de archivos grandes). No afirmar costos nuevos sin medirlos.
4. **Excel (§9.8).** Prefijos RUC distintos de `10` y `20` (por ejemplo `15`, `17`) se marcan «requiere revisión humana». Si la pregunta no aclara la obligación, preguntar cuál: el cronograma de obligaciones mensuales y el de atraso de registros electrónicos son tablas distintas y tienen fechas distintas. No asumir diferencias entre persona natural y empresa en el cronograma mensual, que depende del último dígito. La columna «Buenos contribuyentes y UESP» no se puede decidir solo con el RUC, así que esos casos van a revisión humana. «Este mes» en diciembre corresponde al período tributario de noviembre y la respuesta debe decirlo.
5. **Enlaces.** Se elimina la expectativa de que alguien pegue una lista manual de enlaces. **Cualquier página dentro de `sunat.gob.pe`, `gob.pe` y `mef.gob.pe` es válida**; la IA descubre secciones dentro de esos dominios (Fase 2). La tabla de enlaces oficiales es solo un atajo sembrado leyendo el menú real del sitio. `mef.gob.pe` bloquea consultas automáticas en su página principal, así que puede fallar.
6. **Normalización (§9.2).** «Entendí tu consulta como…» se muestra **solo** cuando la IA cambió algo de lo escrito o cuando la confianza es baja; en los demás casos interpreta en silencio lo máximo posible. La corrección debe tolerar errores humanos (palabras pegadas, letras cambiadas, sin tildes), sin cambiar el sentido tributario sin confirmación visible.
7. **Restricciones.** La IA no se reentrena; `verificado: true` solo con decisión humana expresa del supervisor; los botones conservan la semántica provisional v0 ya documentada en §9.1.
