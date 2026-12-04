"use client";

import { Suspense, useCallback, useEffect, useState, useTransition } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { API_URL } from "@/lib/api";
import { puedeVerAlertas } from "@/lib/alertas";
import { getToken } from "@/lib/auth";
import { DEMO_MODE } from "@/lib/demo";

type EmpresaAcceso = {
  id: string;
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

const TIPOS = [
  { value: "RCE_TXT", label: "SIRE RCE (TXT)" },
  { value: "RVIE_TXT", label: "SIRE RVIE (TXT)" },
  { value: "CONTANET_XLSX", label: "Contanet (XLSX)" },
] as const;

const FINALES = new Set(["procesada", "error"]);

function mesActual(): string {
  const now = new Date();
  return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function erroresVisibles(errores: Carga["errores"]): string {
  if (!errores) return "";
  return JSON.stringify(errores, null, 2);
}

function CargaCard({
  carga,
  onUpdate,
}: {
  carga: Carga;
  onUpdate: (carga: Carga) => void;
}) {
  useEffect(() => {
    if (FINALES.has(carga.estado)) return;

    const token = getToken();
    if (!token) return;

    const source = new EventSource(
      `${API_URL}/cargas/${carga.id}/eventos?access_token=${encodeURIComponent(token)}`,
    );

    source.addEventListener("progreso", (event) => {
      try {
        const data = JSON.parse(event.data) as Carga & { final?: boolean };
        onUpdate(data);
        if (data.final || FINALES.has(data.estado)) source.close();
      } catch {
        // evento SSE invalido se ignora
      }
    });

    source.onerror = () => source.close();
    return () => source.close();
  }, [carga.id, carga.estado, onUpdate]);

  return (
    <li className="rounded-xl border border-zinc-200 bg-white p-4 shadow-sm">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="font-medium text-zinc-950">{carga.tipo}</p>
          <p className="text-sm text-zinc-600">
            Periodo {carga.anio_mes} · {carga.sha256.slice(0, 12)}…
          </p>
        </div>
        <span className="rounded-full bg-zinc-100 px-3 py-1 text-xs font-medium uppercase tracking-wide text-zinc-700">
          {carga.estado}
        </span>
      </div>
      <p className="mt-2 text-sm text-zinc-600">
        filas OK: {carga.filas_ok ?? "—"} · errores: {carga.filas_error ?? "—"}
      </p>
      {erroresVisibles(carga.errores) ? (
        <pre className="mt-3 max-h-48 overflow-auto rounded-lg bg-zinc-950 p-3 text-xs text-zinc-50">
          {erroresVisibles(carga.errores)}
        </pre>
      ) : null}
    </li>
  );
}

function CargasInner() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;

  const [tipo, setTipo] = useState<(typeof TIPOS)[number]["value"]>("RCE_TXT");
  const [anioMes, setAnioMes] = useState(mesActual);
  const [archivo, setArchivo] = useState<File | null>(null);
  const [cargas, setCargas] = useState<Carga[]>([]);
  const [roles, setRoles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mensaje, setMensaje] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  useEffect(() => {
    let cancelado = false;
    const token = getToken();
    if (!token) return;

    async function cargarRoles() {
      try {
        const response = await fetch(`${API_URL}/empresas`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!response.ok) return;
        const body = (await response.json()) as EmpresaAcceso[];
        if (!cancelado) {
          setRoles(body.find((item) => item.id === empresaId)?.roles ?? []);
        }
      } catch {
        // El enlace a alertas simplemente no se muestra si no hay roles.
      }
    }

    void cargarRoles();
    return () => {
      cancelado = true;
    };
  }, [empresaId]);

  const loadCargas = useCallback(async () => {
    const token = getToken();
    if (!token) return;

    try {
      const response = await fetch(`${API_URL}/empresas/${empresaId}/cargas`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) throw new Error("cargas");
      const body = (await response.json()) as Carga[];
      setCargas(body);
      setError(null);
    } catch {
      setError("No se pudieron cargar las cargas.");
    } finally {
      setLoading(false);
    }
  }, [empresaId]);

  useEffect(() => {
    startTransition(() => {
      void loadCargas();
    });
  }, [loadCargas, startTransition]);

  const onUpdate = useCallback((actualizada: Carga) => {
    setCargas((prev) =>
      prev.map((c) => (c.id === actualizada.id ? { ...c, ...actualizada } : c)),
    );
  }, []);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = getToken();
    if (!token) return;

    setPending(true);
    setError(null);
    setMensaje(null);

    try {
      if (!archivo) throw new Error("sin archivo");

      const form = new FormData();
      form.append("archivo", archivo);
      form.append("anio_mes", anioMes);
      form.append("tipo", tipo);

      const response = await fetch(`${API_URL}/empresas/${empresaId}/cargas`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });

      if (!response.ok) {
        const detail = await response.text();
        throw new Error(detail || "subida");
      }

      setMensaje("Carga enviada.");
      setArchivo(null);
      await loadCargas();
    } catch (err) {
      setError(
        err instanceof Error && err.message && err.message !== "subida"
          ? err.message
          : "No se pudo subir el archivo. Revisa tipo, periodo, extension y tamaño.",
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="mx-auto min-h-screen w-full max-w-4xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <Link
            href="/empresas"
            className="text-sm font-medium text-zinc-600 hover:text-zinc-950"
          >
            ← Mis empresas
          </Link>
          <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Cargas de la empresa
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Sube SIRE RCE/RVIE (TXT) o Contanet (XLSX), máximo 50 MB.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {puedeVerAlertas(roles) ? (
            <Link
              href={`/empresas/${empresaId}/alertas`}
              className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
            >
              Ver alertas
            </Link>
          ) : null}
          <LogoutButton />
        </div>
      </header>

      {DEMO_MODE ? (
        <section
          aria-label="Archivos de demo"
          className="mt-6 rounded-2xl border border-sky-200 bg-sky-50 p-4 text-sm text-sky-950"
        >
          <h2 className="font-semibold">Archivos de demo</h2>
          <p className="mt-1">
            Usa los dos archivos de la carpeta{" "}
            <code className="rounded bg-white px-1 py-0.5">
              muestras\cruce\
            </code>
            : <code className="rounded bg-white px-1 py-0.5">compras_rce.txt</code>{" "}
            (tipo SIRE RCE) y{" "}
            <code className="rounded bg-white px-1 py-0.5">
              compras_contanet.xlsx
            </code>{" "}
            (tipo Contanet), ambos del período 2026-11.
          </p>
        </section>
      ) : null}

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
        <form className="space-y-4" onSubmit={onSubmit}>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="tipo" className="text-sm font-medium text-zinc-800">
                Tipo
              </label>
              <select
                id="tipo"
                value={tipo}
                onChange={(event) =>
                  setTipo(event.target.value as (typeof TIPOS)[number]["value"])
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2"
              >
                {TIPOS.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="periodo" className="text-sm font-medium text-zinc-800">
                Periodo (mes)
              </label>
              <input
                id="periodo"
                name="anio_mes"
                type="month"
                value={`${anioMes.slice(0, 4)}-${anioMes.slice(4, 6)}`}
                onChange={(event) =>
                  setAnioMes(event.target.value.replace("-", "").slice(0, 6))
                }
                className="w-full rounded-lg border border-zinc-300 px-3 py-2"
                required
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="archivo" className="text-sm font-medium text-zinc-800">
              Archivo
            </label>
            <input
              id="archivo"
              name="archivo"
              type="file"
              accept={tipo === "CONTANET_XLSX" ? ".xlsx" : ".txt"}
              onChange={(event) => setArchivo(event.target.files?.[0] ?? null)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2"
              required
            />
          </div>

          {error ? (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          ) : null}
          {mensaje ? <p className="text-sm text-emerald-700">{mensaje}</p> : null}

          <button
            type="submit"
            disabled={pending || !archivo}
            className="rounded-lg bg-zinc-950 px-4 py-2.5 font-medium text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {pending ? "Subiendo..." : "Subir archivo"}
          </button>
        </form>
      </section>

      <section className="mt-6" aria-live="polite">
        <h2 className="text-lg font-semibold text-zinc-950">Cargas</h2>
        {loading ? <p className="mt-3 text-zinc-600">Cargando...</p> : null}
        <ul className="mt-3 grid gap-3">
          {cargas.map((carga) => (
            <CargaCard key={carga.id} carga={carga} onUpdate={onUpdate} />
          ))}
        </ul>
      </section>
    </main>
  );
}


export default function CargasPage() {
  return (
    <Suspense fallback={<main className="p-8">Cargando...</main>}>
      <CargasInner />
    </Suspense>
  );
}
