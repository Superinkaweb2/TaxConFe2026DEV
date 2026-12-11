"use client";

import { useState } from "react";

import { Auth0LoginButton } from "@/components/Auth0LoginButton";
import { BrandText } from "@/components/BrandText";
import { AUTH0_ENABLED } from "@/lib/auth0-config";

export default function LoginPage() {
  const [error, setError] = useState<string | null>(null);

  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4 py-8">
      <section className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm">
        <h1 className="text-2xl text-zinc-950">
          <BrandText />
        </h1>
        <p className="mt-3 text-sm text-zinc-600">
          Accede con tu cuenta corporativa. El acceso se valida con Auth0 y el
          email verificado debe coincidir con una cuenta activa.
        </p>

        <div className="mt-6 space-y-3">
          {AUTH0_ENABLED ? (
            <Auth0LoginButton onError={setError} />
          ) : (
            <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">
              Auth0 no está configurado. Contacta al administrador de la
              plataforma.
            </p>
          )}

          {error ? (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          ) : null}
        </div>
      </section>
    </main>
  );
}
