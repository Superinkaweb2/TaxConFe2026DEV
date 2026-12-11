"use client";

import { useCallback, useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiFetch } from "@/lib/api";
import { puedeVerAlertas } from "@/lib/alertas";
import { clearToken, getToken } from "@/lib/auth";

type Empresa = {
  id: string;
  ruc: string;
  razon_social: string;
  regimen: string | null;
  config: Record<string, unknown>;
  activo: boolean;
  creado_en: string | null;
  roles: string[];
};

export default function MisEmpresasPage() {
  const router = useRouter();
  const [empresas, setEmpresas] = useState<Empresa[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  const cargarEmpresas = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    try {
      const response = await apiFetch("/empresas", {
        headers: { Authorization: `Bearer ${token}` },
      });

      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error("empresas");
      }

      const body = (await response.json()) as Empresa[];
      setEmpresas(body);
    } catch {
      setError("No se pudieron cargar tus empresas.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    startTransition(() => {
      void cargarEmpresas();
    });
  }, [cargarEmpresas, startTransition]);

  return (
    <main className="mx-auto min-h-screen w-full max-w-4xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <BrandText className="text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Mis empresas
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Solo se muestran empresas visibles por tu membresía o permiso admin FF.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {empresas.some((empresa) => empresa.roles.includes("superadmin")) ? (
            <Link
              href="/superadmin"
              className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
            >
              Superadmin
            </Link>
          ) : null}
          <LogoutButton />
        </div>
      </header>

      <section className="mt-6" aria-live="polite">
        {loading ? <p className="text-zinc-600">Cargando...</p> : null}
        {error ? (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        ) : null}

        {!loading && !error && empresas.length === 0 ? (
          <p className="rounded-xl border border-zinc-200 bg-white p-4 text-zinc-600">
            No hay empresas visibles.
          </p>
        ) : null}

        <ul className="grid gap-3">
          {empresas.map((empresa) => (
            <li
              key={empresa.id}
              className="rounded-xl border border-zinc-200 bg-white p-4 shadow-sm"
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <Link
                  href={`/empresas/${empresa.id}`}
                  className="group min-w-0 flex-1"
                >
                  <p className="font-medium text-zinc-950 group-hover:underline">
                    {empresa.razon_social}
                  </p>
                  <p className="text-sm text-zinc-600">
                    RUC {empresa.ruc}
                    {empresa.regimen ? ` · ${empresa.regimen}` : ""}
                  </p>
                </Link>
                <div className="flex flex-wrap items-center gap-3">
                  <span className="text-xs font-medium uppercase tracking-wide text-zinc-500">
                    {empresa.activo ? "activa" : "inactiva"}
                  </span>
                  <Link
                    href={`/empresas/${empresa.id}`}
                    className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
                  >
                    Panel
                  </Link>
                  {puedeVerAlertas(empresa.roles) ? (
                    <Link
                      href={`/empresas/${empresa.id}/alertas`}
                      className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
                    >
                      Alertas
                    </Link>
                  ) : null}
                  <Link
                    href={`/empresas/${empresa.id}/cargas`}
                    className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
                  >
                    Cargas
                  </Link>
                </div>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
