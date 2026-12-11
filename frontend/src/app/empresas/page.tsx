"use client";

import type { FormEvent } from "react";
import { useCallback, useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiErrorMessage, apiFetch } from "@/lib/api";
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

const EMPRESA_VACIA = { ruc: "", razon_social: "", regimen: "" };

export default function MisEmpresasPage() {
  const router = useRouter();
  const [empresas, setEmpresas] = useState<Empresa[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mostrarFormulario, setMostrarFormulario] = useState(false);
  const [nuevaEmpresa, setNuevaEmpresa] = useState(EMPRESA_VACIA);
  const [guardando, setGuardando] = useState(false);
  const [errorFormulario, setErrorFormulario] = useState<string | null>(null);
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

  async function crearEmpresa(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setGuardando(true);
    setErrorFormulario(null);
    try {
      const response = await apiFetch("/empresas", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ruc: nuevaEmpresa.ruc.trim(),
          razon_social: nuevaEmpresa.razon_social.trim(),
          regimen: nuevaEmpresa.regimen.trim() || null,
        }),
      });
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error(
          await apiErrorMessage(
            response,
            "No se pudo registrar la empresa. Revisa el RUC.",
          ),
        );
      }
      const creada = (await response.json()) as Empresa;
      setEmpresas((previas) =>
        [...previas, creada].sort((a, b) =>
          a.razon_social.localeCompare(b.razon_social),
        ),
      );
      setNuevaEmpresa(EMPRESA_VACIA);
      setMostrarFormulario(false);
      router.push(`/empresas/${creada.id}`);
    } catch (err) {
      setErrorFormulario(
        err instanceof Error
          ? err.message
          : "No se pudo registrar la empresa.",
      );
    } finally {
      setGuardando(false);
    }
  }

  const puedeCrearEmpresa = empresas.some((empresa) =>
    empresa.roles.includes("admin"),
  );

  return (
    <main className="mx-auto min-h-screen w-full max-w-4xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <BrandText className="text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Mis empresas
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Solo se muestran empresas visibles por tu membresía o permiso admin
            FF. Los administradores pueden registrar empresas y gestionar sus
            usuarios.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {puedeCrearEmpresa ? (
            <button
              type="button"
              onClick={() => {
                setErrorFormulario(null);
                setMostrarFormulario((visible) => !visible);
              }}
              className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800"
            >
              {mostrarFormulario ? "Cerrar formulario" : "Registrar empresa"}
            </button>
          ) : null}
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

      {mostrarFormulario ? (
        <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-zinc-950">
            Registrar empresa
          </h2>
          <p className="mt-1 text-sm text-zinc-600">
            Quedarás como administrador de la nueva empresa y podrás asignarle
            usuarios con roles operativos.
          </p>
          <form className="mt-4 grid gap-4 sm:grid-cols-2" onSubmit={crearEmpresa}>
            <label className="space-y-1.5 text-sm font-medium text-zinc-800">
              RUC
              <input
                required
                inputMode="numeric"
                pattern="[0-9]{11}"
                maxLength={11}
                minLength={11}
                value={nuevaEmpresa.ruc}
                onChange={(event) =>
                  setNuevaEmpresa((previa) => ({
                    ...previa,
                    ruc: event.target.value.replace(/\D/g, ""),
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
            </label>
            <label className="space-y-1.5 text-sm font-medium text-zinc-800">
              Razón social
              <input
                required
                maxLength={300}
                value={nuevaEmpresa.razon_social}
                onChange={(event) =>
                  setNuevaEmpresa((previa) => ({
                    ...previa,
                    razon_social: event.target.value,
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
            </label>
            <label className="space-y-1.5 text-sm font-medium text-zinc-800 sm:col-span-2">
              Régimen (opcional)
              <input
                maxLength={100}
                value={nuevaEmpresa.regimen}
                onChange={(event) =>
                  setNuevaEmpresa((previa) => ({
                    ...previa,
                    regimen: event.target.value,
                  }))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 font-normal text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
            </label>
            {errorFormulario ? (
              <p role="alert" className="text-sm text-red-600 sm:col-span-2">
                {errorFormulario}
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <button
                type="submit"
                disabled={guardando}
                className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {guardando ? "Registrando..." : "Registrar empresa"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setMostrarFormulario(false);
                  setErrorFormulario(null);
                }}
                className="rounded-lg border border-zinc-300 px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-100"
              >
                Cancelar
              </button>
            </div>
          </form>
        </section>
      ) : null}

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
                  {empresa.roles.includes("admin") ? (
                    <Link
                      href={`/empresas/${empresa.id}/usuarios`}
                      className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
                    >
                      Usuarios
                    </Link>
                  ) : null}
                </div>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
