# Demo de CHULLPI (desarrollo)

Guía para preparar y presentar la demo de cargas SIRE/Contanet, cruce y alertas
en Windows 11 con PowerShell. Usa únicamente datos ficticios del seed y de los
generadores de `backend/scripts/`; nunca datos reales de clientes.

## Requisitos

- Docker Desktop iniciado.
- `.env` en la raíz del repositorio (copiado de `.env.example`).
- Backend con su entorno virtual y dependencias instaladas.
- Frontend con `node_modules` instalado.
- Puertos libres: `5432` (PostgreSQL), `6379` (Redis), `8000` (API) y `3000`
  (frontend).

## 1. Levantar PostgreSQL y Redis

Desde la raíz del repositorio:

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA
docker compose up -d db redis
docker compose ps
```

Deben aparecer `proyecto_ia-db-1` y `proyecto_ia-redis-1` en estado `Up`.

## 2. Migrar y preparar los datos de demo

En una terminal:

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA\backend
.venv\Scripts\activate
alembic upgrade head
python scripts\demo_preparar.py
```

`demo_preparar.py`:

- ejecuta el seed idempotente (empresas, usuarios y membresías de prueba);
- genera `muestras\cruce\compras_rce.txt`,
  `muestras\cruce\compras_contanet.xlsx` y `muestras\cruce\esperado.json`;
- genera `muestras\padron_demo.txt` en formato `padron_test_v0`, con todos los
  RUC válidos del período como `ACTIVO` y el RUC de la discrepancia como no
  habido;
- **no carga el padrón**; al final imprime la ruta y el comando opcional.

### Escenario con padrón (opcional)

Si quieres que aparezca la alerta `RUC_NO_HABIDO`, carga el padrón de demo:

```powershell
python scripts\cargar_padron.py ..\muestras\padron_demo.txt
```

El padrón es global en la base de desarrollo. `demo_reset.py` **no** lo borra.
Para volver al escenario sin padrón después de haberlo cargado:

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA
docker compose exec db psql -U chullpi -d chullpi -c "DELETE FROM padron_sunat;"
```

> Hazlo solo en la base de desarrollo. No ejecutes ese `DELETE` en una base con
> datos reales.

## 3. Levantar API, worker y frontend

Usa tres terminales adicionales.

**Terminal A — API:**

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA\backend
.venv\Scripts\activate
uvicorn app.main:app --reload --port 8000
```

**Terminal B — worker ARQ:**

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA\backend
.venv\Scripts\activate
arq app.workers.settings.WorkerSettings
```

**Terminal C — frontend:**

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA\frontend
npm run dev
```

Abre `http://localhost:3000`.

## 4. Credenciales del seed

Contraseña para todos: `chullpi-seed-123!`

| Rol | Email |
| --- | --- |
| Revisor | `revisor@example.test` |
| Cliente | `cliente@example.test` |
| Especialista | `especialista@example.test` |
| Admin FF | `admin@example.test` |

## 5. Pasos de la demo

1. Entra en `http://localhost:3000/login` con `revisor@example.test`.
2. En **Mis empresas**, abre **Empresa de Prueba 01** y entra a **Cargas**.
3. Sube el RCE:
   - **Tipo:** `SIRE RCE (TXT)`
   - **Periodo (mes):** `2026-11`
   - **Archivo:** `..\muestras\cruce\compras_rce.txt`
   - Pulsa **Subir archivo** y espera a que la carga quede en `procesada`.
4. Sube el ERP:
   - **Tipo:** `Contanet (XLSX)`
   - **Periodo (mes):** `2026-11`
   - **Archivo:** `..\muestras\cruce\compras_contanet.xlsx`
   - Pulsa **Subir archivo** y espera a que quede en `procesada`.
5. Entra a **Ver alertas** (o **Alertas** desde Mis empresas), con período
   `2026-11`. Cuando ambas cargas están procesadas, el worker encola el cruce
   automáticamente; si aún no aparece, pulsa **Ejecutar cruce**.
6. Espera el mensaje **Cruce terminado. Se actualizaron las alertas.**
7. Revisa la tabla de alertas y abre una para ver su detalle, clave y traza.
8. Como revisor, cambia el estado de una alerta:
   - abre la alerta, elige **Enviar a revisión**;
   - pulsa **Confirmar En revisión** (el motivo es opcional en esta transición);
   - para **Resolver** o **Descartar**, el motivo es obligatorio.
9. Cierra sesión y entra como `cliente@example.test`. El cliente puede ver
   **Cargas**, pero no el tablero interno de alertas. Abre directamente
   `http://localhost:3000/empresas/00000000-0000-4000-8000-000000000001/alertas`
   y verás el mensaje **No tienes permiso para ver las alertas internas**
   (la API responde `403`).

### Comprobación por API (opcional)

Con la API y el worker levantados, desde PowerShell:

```powershell
$login = Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8000/auth/login" `
  -ContentType "application/json" `
  -Body '{"email":"revisor@example.test","password":"chullpi-seed-123!"}'
$headers = @{ Authorization = "Bearer $($login.access_token)" }
$empresa = "00000000-0000-4000-8000-000000000001"

curl.exe -s -X POST "http://localhost:8000/empresas/$empresa/cargas" `
  -H "Authorization: Bearer $($login.access_token)" `
  -F "anio_mes=202611" -F "tipo=RCE_TXT" `
  -F "archivo=@..\muestras\cruce\compras_rce.txt"

curl.exe -s -X POST "http://localhost:8000/empresas/$empresa/cargas" `
  -H "Authorization: Bearer $($login.access_token)" `
  -F "anio_mes=202611" -F "tipo=CONTANET_XLSX" `
  -F "archivo=@..\muestras\cruce\compras_contanet.xlsx"
```

Espera a que ambas cargas estén `procesada` y consulta el cruce y las alertas:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/empresas/$empresa/cargas" -Headers $headers |
  ConvertTo-Json -Depth 5

Invoke-RestMethod -Uri "http://localhost:8000/empresas/$empresa/periodos/202611/cruces/ultimo" -Headers $headers |
  ConvertTo-Json -Depth 8

Invoke-RestMethod -Uri "http://localhost:8000/empresas/$empresa/alertas?anio_mes=202611&limit=200" -Headers $headers |
  Select-Object -ExpandProperty items |
  Select-Object regla_codigo, severidad, estado, clave |
  Format-Table -AutoSize
```

## 6. Resultado esperado

Los archivos generados producen **9 discrepancias** en total.

### Sin padrón

`padron_cargado = false` y las reglas que necesitan padrón aparecen en
`reglas_omitidas`: `RUC_NO_ACTIVO`, `RUC_NO_EN_PADRON`, `RUC_NO_HABIDO` y
`RUC_SSCO`. Se ven **8 alertas**:

| Código | Cantidad |
| --- | ---: |
| `CRUCE_SIRE_SIN_ERP` | 2 |
| `CRUCE_ERP_SIN_SIRE` | 2 |
| `CRUCE_IMPORTE_DIFERENTE` | 2 |
| `COMP_DUPLICADO` | 1 |
| `RUC_INVALIDO` | 1 |

### Con padrón

`padron_cargado = true`, no hay reglas omitidas y se ven **9 alertas**: las 8
anteriores más `RUC_NO_HABIDO` (1, severidad roja).

## 7. Repetir la demo

Para dejar el período vacío antes de otra presentación:

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA\backend
.venv\Scripts\activate
python scripts\demo_reset.py --si
```

Sin `--si` el script se niega a borrar. El reset elimina solo para la empresa
`00000000-0000-4000-8000-000000000001` y el período `202611`:

- `alerta`
- `cruce_run`
- `comprobante`
- `carga`

No toca otras empresas, no toca `padron_sunat` y conserva la bitácora
(append-only). Después puedes volver a ejecutar `demo_preparar.py` y subir los
archivos de nuevo.

## 8. Cerrar todo

1. En las terminales de API, worker y frontend, pulsa `Ctrl+C`.
2. Desactiva el entorno virtual si lo usaste: `deactivate`.
3. Detén PostgreSQL y Redis desde la raíz:

```powershell
cd F:\proyectosWeb\SUPERINKA\PROYECTO_IA
docker compose stop db redis
```

4. Si quieres eliminar los contenedores (los volúmenes se conservan):
   `docker compose down`.
5. Cierra Docker Desktop si no lo necesitas.

## Problemas frecuentes

- **La carga queda en `pendiente`:** revisa que el worker ARQ esté corriendo y
  que Redis esté arriba (`docker compose ps`).
- **El cruce queda en cola:** el worker debe estar levantado; revisa su
  terminal y vuelve a pulsar **Ejecutar cruce**.
- **El cliente ve 403:** es el comportamiento esperado; el tablero de alertas
  es interno (especialista, revisor o admin FF).
- **No aparece `RUC_NO_HABIDO`:** no se cargó el padrón o `padron_sunat` está
  vacío. Ejecuta el paso opcional de la sección 2 y vuelve a correr el cruce.
