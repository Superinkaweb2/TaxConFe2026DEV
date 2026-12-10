"use client";

import type { FormEvent } from "react";
import { useState } from "react";
import { useRouter } from "next/navigation";

import { Auth0LoginButton } from "@/components/Auth0LoginButton";
import { BrandText } from "@/components/BrandText";
import { apiFetch } from "@/lib/api";
import { setToken } from "@/lib/auth";
import { AUTH0_ENABLED } from "@/lib/auth0-config";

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
      const response = await apiFetch("/empresas", {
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
      const response = await apiFetch("/auth/login", {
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

  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4 py-8">
      <section className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm">
        <h1 className="text-2xl text-zinc-950">
          <BrandText />
        </h1>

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

          {AUTH0_ENABLED ? (
            <div className="space-y-3">
              <div className="flex items-center gap-3" aria-hidden="true">
                <span className="h-px flex-1 bg-zinc-200" />
                <span className="text-xs text-zinc-500">o</span>
                <span className="h-px flex-1 bg-zinc-200" />
              </div>
              <Auth0LoginButton onError={setError} />
            </div>
          ) : null}
        </form>
      </section>
    </main>
  );
}
