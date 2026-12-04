"use client";

import type { FormEvent } from "react";
import { useState } from "react";
import { useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { API_URL } from "@/lib/api";
import { setToken } from "@/lib/auth";
import { DEMO_MODE, DEMO_PASSWORD, DEMO_USERS } from "@/lib/demo";

type LoginResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
};

type EmpresaAcceso = {
  id: string;
};

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function destinoTrasLogin(token: string): Promise<string> {
    try {
      const response = await fetch(`${API_URL}/empresas`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) return "/empresas";
      const empresas = (await response.json()) as EmpresaAcceso[];
      if (empresas.length === 1) return `/empresas/${empresas[0].id}`;
    } catch {
      // Si falla la consulta, la lista de empresas sigue siendo un destino seguro.
    }
    return "/empresas";
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);

    try {
      const response = await fetch(`${API_URL}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });

      if (!response.ok) {
        throw new Error("login");
      }

      const body = (await response.json()) as LoginResponse;
      setToken(body.access_token);
      const destino = await destinoTrasLogin(body.access_token);
      router.replace(destino);
      router.refresh();
    } catch {
      setError("No se pudo iniciar sesión. Revisa email y contraseña.");
    } finally {
      setPending(false);
    }
  }

  function usarUsuario(demoEmail: string) {
    setEmail(demoEmail);
    setPassword(DEMO_PASSWORD);
    setError(null);
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4 py-8">
      <section className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm">
        <BrandText className="text-2xl text-zinc-950" />
        <h1 className="mt-4 text-2xl font-semibold tracking-tight text-zinc-950">
          Iniciar sesión
        </h1>
        <p className="mt-2 text-sm text-zinc-600">
          Accede a tus empresas y al cumplimiento tributario.
        </p>

        <form className="mt-6 space-y-4" onSubmit={onSubmit}>
          <div className="space-y-1.5">
            <label htmlFor="email" className="text-sm font-medium text-zinc-800">
              Email
            </label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="password"
              className="text-sm font-medium text-zinc-800"
            >
              Contraseña
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            />
          </div>

          {error ? (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          ) : null}

          <button
            type="submit"
            disabled={pending}
            className="w-full rounded-lg bg-zinc-950 px-4 py-2.5 font-medium text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {pending ? "Entrando..." : "Entrar"}
          </button>
        </form>

        {DEMO_MODE ? (
          <section
            aria-label="Modo demo"
            className="mt-6 rounded-xl border border-sky-200 bg-sky-50 p-4"
          >
            <h2 className="font-semibold text-sky-950">Modo demo</h2>
            <p className="mt-1 text-sm text-sky-900">
              Elige un usuario de prueba. El botón rellena el correo y la
              contraseña de seed; después pulsa Entrar.
            </p>
            <ul className="mt-3 space-y-3">
              {DEMO_USERS.map((usuario) => (
                <li
                  key={usuario.email}
                  className="rounded-lg border border-sky-200 bg-white p-3"
                >
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <div>
                      <p className="text-sm font-semibold text-zinc-950">
                        {usuario.etiqueta}
                      </p>
                      <p className="text-sm text-zinc-600">
                        {usuario.descripcion}
                      </p>
                      <p className="mt-1 text-xs text-zinc-500">
                        {usuario.email}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => usarUsuario(usuario.email)}
                      aria-label={`Usar este usuario ${usuario.email}`}
                      data-testid={`demo-usar-${usuario.rol}`}
                      className="shrink-0 rounded-lg border border-sky-300 bg-sky-100 px-3 py-1.5 text-sm font-medium text-sky-950 hover:bg-sky-200"
                    >
                      Usar este usuario
                    </button>
                  </div>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs text-sky-900">
              Contraseña de demo: <code>{DEMO_PASSWORD}</code>
            </p>
          </section>
        ) : null}
      </section>
    </main>
  );
}
