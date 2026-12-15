"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiFetch } from "@/lib/api";
import {
  SEVERIDADES,
  SEVERIDAD_CLASS,
  SEVERIDAD_LABEL,
  type AlertaResumen,
  type Cruce,
  etiquetaPeriodo,
  fechaHora,
  puedeVerAlertas,
} from "@/lib/alertas";
import { puedeUsarAsistente } from "@/lib/asistente";
import { clearToken, getToken } from "@/lib/auth";
import { esSupervisor } from "@/lib/evaluaciones";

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

type Carga = {
  id: string;
  empresa_id: string;
  anio_mes: string;
  tipo: string;
  storage_key: string;
  sha256: string;
  estado: string;
  filas_ok: number | null;
  filas_error: number | null;
  errores: unknown[] | Record<string, unknown> | null;
  subido_por: string | null;
  creado_en: string | null;
};

const TIPOS_CARGA = [
  {
    tipo: "RCE_TXT",
    nombre: "SIRE RCE",
    descripcion: "Compras declaradas (TXT)",
  },
  {
    tipo: "CONTANET_XLSX",
    nombre: "Contanet",
    descripcion: "Registro del ERP (XLSX)",
  },
  {
    tipo: "RVIE_TXT",
    nombre: "SIRE RVIE",
    descripcion: "Ventas declaradas (TXT)",
  },
] as const;

const ESTADO_CARGA_LABEL: Record<string, string> = {
  pendiente: "Pendiente",
  procesando: "Procesando",
  procesada: "Procesada",
  error: "Error",
};

const ESTADO_CARGA_CLASS: Record<string, string> = {
  pendiente: "border-amber-200 bg-amber-50 text-amber-800",
  procesando: "border-sky-200 bg-sky-50 text-sky-800",
  procesada: "border-emerald-200 bg-emerald-50 text-emerald-800",
  error: "border-red-200 bg-red-50 text-red-800",
};

const ESTADO_CRUCE_LABEL: Record<string, string> = {
  pendiente: "Pendiente",
  procesando: "Procesando",
  procesada: "Procesada",
  error: "Error",
};

class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function pedir<T>(
  ruta: string,
  token: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await apiFetch(ruta, {
    headers: { Authorization: `Bearer ${token}` },
    signal,
  });
  if (!response.ok) {
    throw new ApiError(
      response.status,
      `La API devolvió HTTP ${response.status}.`,
    );
  }
  return (await response.json()) as T;
}

function mesActual(): string {
  const now = new Date();
  return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function ultimoPeriodoConCargas(cargas: Carga[]): string {
  const periodos = cargas
    .map((carga) => carga.anio_mes)
    .filter((periodo) => /^\d{6}$/.test(periodo))
    .sort();
  return periodos.length > 0 ? periodos[periodos.length - 1] : mesActual();
}

function ultimaCargaDeTipo(cargas: Carga[], tipo: string): Carga | null {
  return cargas.reduce<Carga | null>((ultima, carga) => {
    if (carga.tipo !== tipo) return ultima;
    if (ultima === null) return carga;
    const fechaCarga = carga.creado_en ?? "";
    const fechaUltima = ultima.creado_en ?? "";
    return fechaCarga > fechaUltima ? carga : ultima;
  }, null);
}

function filasProcesadas(carga: Carga): string {
  if (carga.filas_ok === null) return "Filas procesadas: —";
  const errores =
    carga.filas_error !== null && carga.filas_error > 0
      ? ` · ${carga.filas_error} con error`
      : "";
  return `${carga.filas_ok} filas procesadas${errores}`;
}

function BadgeEstadoCarga({ estado }: { estado: string }) {
  const clase =
    ESTADO_CARGA_CLASS[estado] ?? "border-zinc-200 bg-zinc-100 text-zinc-700";
  return (
    <span
      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${clase}`}
    >
      {ESTADO_CARGA_LABEL[estado] ?? estado}
    </span>
  );
}

function EmpresaPanel() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const router = useRouter();

  const [empresa, setEmpresa] = useState<Empresa | null>(null);
  const [cargas, setCargas] = useState<Carga[]>([]);
  const [anioMes, setAnioMes] = useState(mesActual);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [errorCargas, setErrorCargas] = useState<string | null>(null);

  const [resumen, setResumen] = useState<AlertaResumen | null>(null);
  const [ultimoCruce, setUltimoCruce] = useState<Cruce | null>(null);
  const [alertasCargando, setAlertasCargando] = useState(false);
  const [alertasError, setAlertasError] = useState<string | null>(null);

  const verAlertas = empresa !== null && puedeVerAlertas(empresa.roles);
  const verAsistente =
    empresa !== null && puedeUsarAsistente(empresa.roles);
  const verEvaluaciones =
    empresa !== null && esSupervisor(empresa.roles);

  useEffect(() => {
    let cancelado = false;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    const authToken = token;

    async function cargar() {
      try {
        const empresaData = await pedir<Empresa>(
          `/empresas/${empresaId}`,
          authToken,
        );
        if (cancelado) return;
        setEmpresa(empresaData);

        try {
          const cargasData = await pedir<Carga[]>(
            `/empresas/${empresaId}/cargas`,
            authToken,
          );
          if (cancelado) return;
          setCargas(cargasData);
          setAnioMes(ultimoPeriodoConCargas(cargasData));
        } catch (err) {
          if (cancelado) return;
          if (err instanceof ApiError && err.status === 401) {
            clearToken();
            router.replace("/login");
            return;
          }
          setErrorCargas("No se pudieron cargar las cargas de la empresa.");
        }
      } catch (err) {
        if (cancelado) return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (
          err instanceof ApiError &&
          (err.status === 403 || err.status === 404)
        ) {
          setError("No tienes acceso a esta empresa o no existe.");
        } else {
          setError(
            "No se pudo cargar la empresa. Revisa la conexión con la API.",
          );
        }
      } finally {
        if (!cancelado) setCargando(false);
      }
    }

    void cargar();
    return () => {
      cancelado = true;
    };
  }, [empresaId, router]);

  useEffect(() => {
    if (!empresa || !verAlertas || cargando) return;

    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    const authToken = token;

    const controller = new AbortController();
    let cancelado = false;

    async function cargarAlertas() {
      setAlertasCargando(true);
      setAlertasError(null);
      try {
        const [resumenData, cruceData] = await Promise.all([
          pedir<AlertaResumen>(
            `/empresas/${empresaId}/alertas/resumen?anio_mes=${anioMes}`,
            authToken,
            controller.signal,
          ),
          pedir<Cruce>(
            `/empresas/${empresaId}/periodos/${anioMes}/cruces/ultimo`,
            authToken,
            controller.signal,
          ).catch((err: unknown) => {
            if (err instanceof ApiError && err.status === 404) return null;
            throw err;
          }),
        ]);
        if (cancelado) return;
        setResumen(resumenData);
        setUltimoCruce(cruceData);
      } catch (err) {
        if (cancelado) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (err instanceof ApiError && err.status === 403) {
          setAlertasError(
            "No tienes permiso para ver las alertas internas de esta empresa.",
          );
          return;
        }
        setAlertasError("No se pudo cargar el resumen de alertas.");
      } finally {
        if (!cancelado) setAlertasCargando(false);
      }
    }

    void cargarAlertas();
    return () => {
      cancelado = true;
      controller.abort();
    };
  }, [anioMes, cargando, empresa, empresaId, router, verAlertas]);

  const cargasPeriodo = useMemo(
    () => cargas.filter((carga) => carga.anio_mes === anioMes),
    [anioMes, cargas],
  );

  function cambiarPeriodo(valor: string) {
    const limpio = valor.replace("-", "").slice(0, 6);
    if (!/^\d{6}$/.test(limpio)) return;
    setAnioMes(limpio);
    setResumen(null);
    setUltimoCruce(null);
    setAlertasError(null);
  }

  if (cargando) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
        <p className="text-zinc-600">Cargando el panel de la empresa...</p>
      </main>
    );
  }

  if (error || !empresa) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-3xl bg-zinc-50 px-4 py-8 sm:px-6">
        <div className="flex items-center justify-between gap-3">
          <Link
            href="/empresas"
            className="text-sm font-medium text-zinc-600 hover:text-zinc-950"
          >
            ← Mis empresas
          </Link>
          <LogoutButton />
        </div>
        <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
          Panel de la empresa
        </h1>
        <section
          role="alert"
          className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6"
        >
          <h2 className="font-semibold text-amber-900">
            No se pudo abrir la empresa
          </h2>
          <p className="mt-2 text-sm text-amber-900">
            {error ?? "No tienes acceso a esta empresa o no existe."}
          </p>
        </section>
      </main>
    );
  }

  return (
    <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header>
        <div className="flex items-center justify-between gap-3">
          <Link
            href="/empresas"
            className="text-sm font-medium text-zinc-600 hover:text-zinc-950"
          >
            ← Mis empresas
          </Link>
          <LogoutButton />
        </div>
        <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <BrandText className="text-xs uppercase tracking-[0.18em] text-zinc-500" />
            <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
              {empresa.razon_social}
            </h1>
            <p className="mt-1 text-sm text-zinc-600">
              RUC {empresa.ruc}
              {empresa.regimen ? ` · ${empresa.regimen}` : ""}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {empresa.roles.includes("admin") ? (
              <Link
                href={`/empresas/${empresa.id}/usuarios`}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
              >
                Usuarios
              </Link>
            ) : null}
            <span className="inline-flex w-fit rounded-full border border-zinc-200 bg-white px-3 py-1 text-xs font-medium uppercase tracking-wide text-zinc-600">
              {empresa.activo ? "Activa" : "Inactiva"}
            </span>
          </div>
        </div>
      </header>

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="w-full max-w-xs space-y-1.5">
            <label
              htmlFor="periodo"
              className="text-sm font-medium text-zinc-800"
            >
              Período
            </label>
            <input
              id="periodo"
              type="month"
              value={`${anioMes.slice(0, 4)}-${anioMes.slice(4, 6)}`}
              onChange={(event) => cambiarPeriodo(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            />
          </div>
          <p className="text-sm text-zinc-600">
            Mostrando {etiquetaPeriodo(anioMes)}.
          </p>
        </div>
      </section>

      <div
        className={`mt-6 grid gap-3 ${verAlertas ? "sm:grid-cols-3" : ""}`}
      >
        <Link
          href={`/empresas/${empresaId}/cargas`}
          className="flex items-center justify-center rounded-2xl bg-zinc-950 px-6 py-4 text-base font-semibold text-white transition hover:bg-zinc-800"
        >
          Subir archivos
        </Link>
        {verAlertas ? (
          <Link
            href={`/empresas/${empresaId}/alertas`}
            className="flex items-center justify-center rounded-2xl border border-zinc-300 bg-white px-6 py-4 text-base font-semibold text-zinc-950 transition hover:bg-zinc-100"
          >
            Ver alertas
          </Link>
        ) : null}
        {verAsistente ? (
          <Link
            href={`/empresas/${empresaId}/asistente`}
            data-testid="enlace-asistente"
            className="flex items-center justify-center rounded-2xl border border-zinc-300 bg-white px-6 py-4 text-base font-semibold text-zinc-950 transition hover:bg-zinc-100"
          >
            Asistente
          </Link>
        ) : null}
        {verEvaluaciones ? (
          <Link
            href={`/empresas/${empresaId}/evaluaciones`}
            data-testid="enlace-evaluaciones"
            className="flex items-center justify-center rounded-2xl border border-zinc-300 bg-white px-6 py-4 text-base font-semibold text-zinc-950 transition hover:bg-zinc-100"
          >
            Panel del supervisor
          </Link>
        ) : null}
      </div>

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white shadow-sm">
        <div className="border-b border-zinc-200 px-5 py-4">
          <h2 className="text-lg font-semibold text-zinc-950">
            Cargas del período
          </h2>
          <p className="text-sm text-zinc-600">
            Estado de los archivos de {etiquetaPeriodo(anioMes)}.
          </p>
        </div>

        {errorCargas ? (
          <p role="alert" className="px-5 py-4 text-sm text-red-600">
            {errorCargas}
          </p>
        ) : (
          <ul className="divide-y divide-zinc-100">
            {TIPOS_CARGA.map((tipo) => {
              const carga = ultimaCargaDeTipo(cargasPeriodo, tipo.tipo);
              return (
                <li
                  key={tipo.tipo}
                  className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div>
                    <p className="font-medium text-zinc-950">{tipo.nombre}</p>
                    <p className="text-sm text-zinc-600">{tipo.descripcion}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-3 sm:justify-end">
                    {carga ? (
                      <>
                        <BadgeEstadoCarga estado={carga.estado} />
                        <span className="text-sm text-zinc-600">
                          {filasProcesadas(carga)}
                        </span>
                      </>
                    ) : (
                      <span className="inline-flex rounded-full border border-zinc-200 bg-zinc-50 px-2.5 py-0.5 text-xs font-medium text-zinc-600">
                        Pendiente de subir
                      </span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        <div className="border-t border-zinc-200 px-5 py-3">
          <Link
            href={`/empresas/${empresaId}/cargas`}
            className="text-sm font-medium text-zinc-700 hover:text-zinc-950"
          >
            Ver detalle de cargas →
          </Link>
        </div>
      </section>

      {verAlertas ? (
        <section className="mt-6 rounded-2xl border border-zinc-200 bg-white shadow-sm">
          <div className="border-b border-zinc-200 px-5 py-4">
            <h2 className="text-lg font-semibold text-zinc-950">Alertas</h2>
            <p className="text-sm text-zinc-600">
              Contadores y último cruce de {etiquetaPeriodo(anioMes)}.
            </p>
          </div>

          {alertasCargando ? (
            <p className="px-5 py-4 text-sm text-zinc-600">
              Cargando alertas...
            </p>
          ) : alertasError ? (
            <p role="alert" className="px-5 py-4 text-sm text-red-600">
              {alertasError}
            </p>
          ) : (
            <div className="px-5 py-4">
              <div className="grid gap-3 sm:grid-cols-3">
                {SEVERIDADES.map((nivel) => (
                  <div
                    key={nivel}
                    className={`rounded-xl border p-4 ${SEVERIDAD_CLASS[nivel]}`}
                  >
                    <p className="text-sm font-medium">
                      {SEVERIDAD_LABEL[nivel]}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums">
                      {resumen?.por_severidad[nivel] ?? 0}
                    </p>
                  </div>
                ))}
              </div>

              <div className="mt-4 rounded-xl border border-zinc-200 bg-zinc-50 p-4">
                <p className="text-sm font-medium text-zinc-900">
                  Último cruce
                </p>
                {ultimoCruce ? (
                  <p className="mt-1 text-sm text-zinc-600">
                    {fechaHora(ultimoCruce.creado_en)} ·{" "}
                    {ESTADO_CRUCE_LABEL[ultimoCruce.estado] ??
                      ultimoCruce.estado}
                  </p>
                ) : (
                  <p className="mt-1 text-sm text-zinc-600">
                    Aún no hay un cruce en este período.
                  </p>
                )}
                {ultimoCruce?.resumen.padron_cargado === false ? (
                  <p
                    role="status"
                    className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
                  >
                    El padrón SUNAT no está cargado. Las reglas que dependen del
                    padrón no se ejecutaron y el resultado puede estar
                    incompleto.
                  </p>
                ) : null}
              </div>

              <div className="mt-4 flex justify-end">
                <Link
                  href={`/empresas/${empresaId}/alertas`}
                  className="text-sm font-medium text-zinc-700 hover:text-zinc-950"
                >
                  Ver detalle de alertas →
                </Link>
              </div>
            </div>
          )}
        </section>
      ) : null}
    </main>
  );
}

export default function EmpresaPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
          <p className="text-zinc-600">Cargando el panel de la empresa...</p>
        </main>
      }
    >
      <EmpresaPanel />
    </Suspense>
  );
}
