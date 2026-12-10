# Despliegue público sin costo

Objetivo: frontend en Vercel y API + PostgreSQL + Redis + worker en tu PC,
expuestos con el dominio fijo gratuito de ngrok. Solo datos ficticios de demo.

## 1. Requisitos

- Cuenta gratuita de GitHub y repositorio **privado**.
- Cuenta gratuita de Vercel conectada a GitHub.
- Cuenta gratuita de ngrok y el CLI instalado (`ngrok version`).
- Docker Desktop, Node.js, Python y el proyecto funcionando en local.

## 2. Preparar `.env` en la raíz

Copia `.env.example` a `.env` si todavía no existe y ajusta como mínimo:

```dotenv
ENV=production
SEED_PASSWORD=<contraseña larga y única para los usuarios semilla>
JWT_SECRET=<secreto largo y aleatorio>
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,https://<tu-proyecto>.vercel.app
NGROK_DOMAIN=<tu-dominio>.ngrok-free.dev
```

- `SEED_PASSWORD` es obligatoria con `ENV=production`; el seed falla si falta.
- `CORS_ORIGINS` es una lista separada por comas, sin barra final. Agrega la URL
  exacta de producción de Vercel y, si usas previews, sus URLs.
- `NGROK_DOMAIN` es el dominio dev fijo de tu cuenta. Si lo dejas vacío, ngrok
  usa automáticamente el dominio asignado a tu cuenta.
- `.env` está ignorado por git. No lo subas, no lo pegues en el chat y no
  escribas estos valores en `DEMO.md`, `.bat` ni en el repositorio.

`DEMO_PUBLICO.bat` fuerza `ENV=production`, así que no arranca si falta
`SEED_PASSWORD`. `DEMO_INICIAR.bat` usa `ENV=development`.

## 3. Subir el repositorio privado a GitHub

Desde la raíz del proyecto:

```powershell
git status
git ls-files
git add .
git commit -m "T6.1: preparar despliegue publico"
git remote -v
```

Si no hay remoto:

```powershell
git remote add origin https://github.com/<usuario>/<repositorio>.git
git branch -M main
git push -u origin main
```

Antes de subir, revisa que `git ls-files` no muestre `.env`, `logs/`,
`corpus/oficial/`, `node_modules/`, `.venv/` ni archivos reales de clientes.
El repositorio debe crearse **privado** en GitHub.

## 4. Importar el frontend en Vercel

1. En Vercel, **Add New → Project** e importa el repositorio privado.
2. Framework Preset: **Next.js**.
3. **Root Directory:** `frontend`.
4. Build Command: `npm run build` (valor por defecto).
5. Output Directory: `.next` (valor por defecto).
6. En **Environment Variables**, agrega para Production (y Preview si aplica):

   ```text
   NEXT_PUBLIC_API_URL=https://<tu-dominio>.ngrok-free.dev
   ```

   Es la única variable del frontend y debe coincidir exactamente con la URL
   pública de la API, sin barra final.
7. Pulsa **Deploy** y copia la URL de producción, por ejemplo
   `https://tax-con-fe.vercel.app`.

`NEXT_PUBLIC_API_URL` se incrusta en el build: si cambia el dominio de ngrok,
actualiza la variable y vuelve a desplegar.

Vuelve a `.env` y agrega esa URL de Vercel a `CORS_ORIGINS`.

## 5. Configurar ngrok

El authtoken se configura una sola vez y ngrok lo guarda fuera del repositorio:

```powershell
ngrok config add-authtoken <TU_TOKEN>
```

No escribas el token en `DEMO_PUBLICO.bat`, `.env`, `docs/` ni en ningún archivo
versionado.

El plan gratuito incluye un dominio dev fijo. Para verlo, entra a
`https://dashboard.ngrok.com/domains` y copia el valor terminado en
`.ngrok-free.dev` o `.ngrok-free.app`; colócalo en `NGROK_DOMAIN`.

## 6. Arrancar la demo pública

Haz doble clic en `DEMO_PUBLICO.bat` (raíz del proyecto). El script:

- levanta PostgreSQL y Redis con Docker;
- aplica migraciones y ejecuta el seed (exige `SEED_PASSWORD`);
- inicia API, worker ARQ y el frontend local en segundo plano;
- **no abre el login local**;
- inicia ngrok hacia el puerto `8000` con `NGROK_DOMAIN`;
- muestra la URL pública de la API y las instrucciones de Vercel.

Espera el mensaje **DEMO PÚBLICA LISTA**. La API pública debe ser la misma que
pusiste en `NEXT_PUBLIC_API_URL`. Si cambias `CORS_ORIGINS` o el dominio,
cierra con `DEMO_CERRAR.bat` y vuelve a iniciar.

Para cerrar todo (incluido ngrok): `DEMO_CERRAR.bat`.

## 7. Probar

1. Comprueba la API pública (usa `curl.exe` en Windows):

   ```powershell
   curl.exe -H "ngrok-skip-browser-warning: true" https://<tu-dominio>.ngrok-free.dev/health
   ```

   Debe responder `{"ok":true}`.

2. Abre la URL de Vercel. Si es la primera visita al dominio ngrok, el
   navegador puede mostrar una vez la advertencia de ngrok; las llamadas de la
   aplicación ya envían `ngrok-skip-browser-warning: true`.
3. Inicia sesión con un usuario semilla y la contraseña de `SEED_PASSWORD`.
   Verifica en la pestaña Network que las llamadas a la API llevan
   `ngrok-skip-browser-warning: true` y `Authorization`.
4. Prueba el recorrido de `docs/DEMO.md`: cargas, cruce, alertas y asistente.
5. Si aparece un error de CORS, revisa que `CORS_ORIGINS` tenga el origen exacto
   de Vercel (con `https://` y sin `/` al final) y reinicia la demo.

Los logs de los procesos quedan en `logs/` (ignorado por git). No los subas.

## 8. Seguridad y límites del plan gratuito

- El PC debe estar encendido, con Docker y ngrok activos; si se suspende, la API
  deja de responder.
- El plan gratuito de ngrok permite un dominio dev fijo y muestra una
  advertencia a navegaciones HTML nuevas; las llamadas `fetch` de la aplicación
  la evitan con la cabecera configurada.
- Usa solo las empresas ficticias del seed. No cargues datos reales de clientes.
- Mantén el repositorio privado, no publiques `.env` y usa una contraseña de
  seed distinta a cualquier contraseña real. Al terminar la demo, cierra el
  túnel con `DEMO_CERRAR.bat`.
