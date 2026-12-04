/**
 * Modo demo local.
 *
 * `NEXT_PUBLIC_DEMO_MODE` se activa únicamente desde `scripts/demo_iniciar.ps1`
 * y vale `false` si no está definida. Nunca debe activarse en producción: el
 * recuadro muestra usuarios y la contraseña de seed.
 */
export const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "true";

/** Debe coincidir con `SEED_PASSWORD_DEFAULT` de backend/scripts/seed.py. */
export const DEMO_PASSWORD = "taxconfe-seed-123!";

export type DemoUser = {
  rol: "admin" | "especialista" | "revisor" | "cliente";
  etiqueta: string;
  email: string;
  descripcion: string;
};

export const DEMO_USERS: DemoUser[] = [
  {
    rol: "admin",
    etiqueta: "Admin FF",
    email: "admin@example.test",
    descripcion: "Ve y administra todas las empresas de la demo.",
  },
  {
    rol: "especialista",
    etiqueta: "Especialista",
    email: "especialista@example.test",
    descripcion: "Sube archivos y prepara los cruces de su empresa.",
  },
  {
    rol: "revisor",
    etiqueta: "Revisor",
    email: "revisor@example.test",
    descripcion: "Revisa y cambia el estado de las alertas.",
  },
  {
    rol: "cliente",
    etiqueta: "Cliente",
    email: "cliente@example.test",
    descripcion: "Consulta el panel y las cargas, sin alertas internas.",
  },
];
