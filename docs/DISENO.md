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
- Contexto del LLM limitado a 4096 tokens (`num_ctx`).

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
