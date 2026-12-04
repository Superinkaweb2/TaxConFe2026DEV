# Tax con Fe — Frontend

Interfaz web (Next.js App Router + Tailwind) para el cumplimiento tributario
mensual de FF Asesoría Fiscal.

## Desarrollo

```bash
npm install
npm run dev
```

Abre [http://localhost:3000](http://localhost:3000). La API se configura con
`NEXT_PUBLIC_API_URL` (por defecto `http://localhost:8000`).

## Modo demo

`NEXT_PUBLIC_DEMO_MODE=true` muestra en el login el recuadro **Modo demo** con
los usuarios de prueba y rellena su contraseña de seed. Vale `false` por
defecto y **nunca** debe activarse en producción. Solo lo activa
`DEMO_INICIAR.bat`; la guía completa está en `docs/DEMO.md`.

## Comandos

```bash
npm run lint
npm run build
```
