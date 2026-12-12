# Demo local de Tax con Fe (solo local)

> **Solo local / desarrollo.** Este documento describe la demo local con Docker + seed.
> No usar para la demo cloud (Vercel + Modal + Neon + Auth0). Para la demo cloud ver `docs/DESPLIEGUE.md`.
> No incluye contraseñas ni secretos; la contraseña local del seed se define en `.env` (`SEED_PASSWORD`).

## Iniciar (local)

1. Haz doble clic en `DEMO_INICIAR.bat` (en la raíz del proyecto).
2. Espera el mensaje **DEMO LISTA**. El script abre `http://localhost:3000/login`.
3. Inicia sesión con un usuario semilla y la contraseña definida en `SEED_PASSWORD` (en `ENV=development` el seed usa la contraseña de desarrollo si falta).

| Rol | Usuario | Qué puede hacer en la demo |
| --- | --- | --- |
| Admin FF | `admin@example.test` | Ve y administra las 9 empresas de prueba. |
| Especialista | `especialista@example.test` | Sube archivos y prepara los cruces de la empresa 01. |
| Revisor | `revisor@example.test` | Revisa alertas y cambia su estado; puede resolverlas. |
| Cliente | `cliente@example.test` | Consulta el panel y las cargas, sin alertas internas. |

## Limitaciones
- La demo local usa Docker (Postgres/Redis/MinIO) y worker ARQ.
- La demo cloud (Modal) **no** tiene Redis/worker: cargas y cruces no funcionan allí.
- Usa solo datos ficticios. No cargar datos reales de clientes.

## Cerrar
Haz doble clic en `DEMO_CERRAR.bat`. Detiene API, worker, frontend, PostgreSQL y Redis. No cierra Docker Desktop ni borra los datos.
