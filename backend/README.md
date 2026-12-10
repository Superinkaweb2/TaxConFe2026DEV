# Backend Tax con Fe

FastAPI + SQLAlchemy async + PostgreSQL. La API usa `chullpi_app`; las migraciones y el seed usan `DATABASE_URL_OWNER`.

## Comandos

```powershell
cd backend
.\.venv\Scripts\activate
alembic upgrade head
python scripts/seed.py
```

Antes de `alembic upgrade head`, en la raíz del repo: `docker compose up -d db`. No iniciar servicios extra si no se necesitan.

## Datos semilla (solo desarrollo)

`scripts/seed.py` usa el rol dueño y es idempotente: ejecutarlo dos veces no duplica empresas, usuarios ni membresías. No usar con datos reales ni en producción.

Crea 9 empresas ficticias `Empresa de Prueba 01`...`Empresa de Prueba 09` con RUC de prueba `20000000001`...`20000000009`. Nombres y RUC no corresponden a entidades reales.

Usuarios de ejemplo, todos con membresías ficticias:

| Email | Rol | `es_admin_ff` |
|---|---|---|
| `admin@example.test` | `admin` en todas; FF admin ve todas | `true` |
| `especialista@example.test` | `especialista` en `Empresa de Prueba 01` | `false` |
| `revisor@example.test` | `revisor` en `Empresa de Prueba 01` | `false` |
| `cliente@example.test` | `cliente` en `Empresa de Prueba 01` | `false` |

La contraseña de todos los usuarios semilla se toma de `SEED_PASSWORD` (en `.env` o en el entorno). Solo con `ENV=development` puedes omitirla: en ese caso se usa la contraseña histórica de desarrollo. Con cualquier otro `ENV`, el seed falla con un aviso. Nunca usar una contraseña real. `.env` no se sube al repositorio.

El login usa JWT (`JWT_SECRET`, `JWT_EXPIRE_MINUTES`) y bcrypt. MFA TOTP (`mfa_secret`, `mfa_activo`, `pyotp`) está como campo y hook; no se fuerza todavía.
