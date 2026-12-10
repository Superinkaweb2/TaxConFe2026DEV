"use client";

import { useAuth0 } from "@auth0/auth0-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { BrandText } from "@/components/BrandText";
import { apiFetch } from "@/lib/api";
import { setToken } from "@/lib/auth";
import { AUTH0_ENABLED } from "@/lib/auth0-config";

type TokenResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
};

export default function Auth0CallbackPage() {
  const router = useRouter();
  const { isLoading, isAuthenticated, error, getIdTokenClaims } = useAuth0();
  const [errorLocal, setErrorLocal] = useState<string | null>(null);
  const procesado = useRef(false);
  const mensajeError =
    errorLocal ??
    (error
      ? "Auth0 no pudo iniciar sesión."
      : !AUTH0_ENABLED
        ? "Auth0 no está configurado."
        : !isLoading && !isAuthenticated
          ? "No se pudo validar la sesión de Auth0."
          : null);

  useEffect(() => {
    if (!AUTH0_ENABLED) return;
    if (procesado.current || isLoading) return;

    if (error) {
      procesado.current = true;
      return;
    }
    if (!isAuthenticated) {
      procesado.current = true;
      return;
    }

    procesado.current = true;

    async function completarLogin() {
      try {
        const claims = await getIdTokenClaims();
        const idToken = claims?.__raw;
        if (!idToken) throw new Error("sin_id_token");

        const response = await apiFetch("/auth/auth0", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id_token: idToken }),
        });
        if (!response.ok) throw new Error("auth0_rechazado");

        const body = (await response.json()) as TokenResponse;
        setToken(body.access_token);
        router.replace("/empresas");
        router.refresh();
      } catch {
        setErrorLocal(
          "No se pudo iniciar sesión. Revisa que tu email esté verificado y que exista una cuenta local activa.",
        );
      }
    }

    void completarLogin();
  }, [error, getIdTokenClaims, isAuthenticated, isLoading, router]);

  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4 py-8">
      <section className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm">
        <h1 className="text-2xl text-zinc-950">
          <BrandText />
        </h1>
        {mensajeError ? (
          <div className="mt-6 space-y-4">
            <p role="alert" className="text-sm text-red-600">
              {mensajeError}
            </p>
            <Link
              href="/login"
              className="block rounded-lg border border-zinc-300 px-4 py-2.5 text-center font-medium text-zinc-950 hover:bg-zinc-50"
            >
              Volver al login
            </Link>
          </div>
        ) : (
          <p className="mt-6 text-sm text-zinc-600">
            {isLoading ? "Conectando con Auth0..." : "Validando tu acceso..."}
          </p>
        )}
      </section>
    </main>
  );
}
