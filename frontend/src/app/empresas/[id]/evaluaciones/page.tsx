"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiFetch } from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";
import {
  type EvaluacionOut,
  ACCION_EVALUACION,
  ESTADO_EVALUACION_LABEL,
  esSupervisor,
  textoRespuestaEvaluada,
} from "@/lib/evaluaciones";

type Empresa = {
  id: string;
  razon_social: string;
  roles: string[];
};

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function pedir<T>(ruta: string, token: string): Promise<T> {
  const response = await apiFetch(ruta, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: string }
      | null;
    throw new ApiError(response.status, body?.detail ?? `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

function fechaHora(valor: string | null): string {
  if (!valor) return "—";
  const fecha = new Date(valor);
  return Number.isNaN(fecha.getTime()) ? valor : fecha.toLocaleString("es-PE");
}

const ESTADO_CLASS: Record<string, string> = {
  pendiente_revision: "border-amber-200 bg-amber-50 text-amber-800",
  aprobada: "border-emerald-200 bg-emerald-50 text-emerald-800",
  rechazada: "border-red-200 bg-red-50 text-red-800",
  desaprobada: "border-zinc-200 bg-zinc-100 text-zinc-700",
};

function SupervisorPanel() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const router = useRouter();

  const [empresa, setEmpresa] = useState<Empresa | null>(null);
  const [evaluaciones, setEvaluaciones] = useState<EvaluacionOut[]>([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [estadoFiltro, setEstadoFiltro] = useState("");
  const [comentarios, setComentarios] = useState<Record<string, string>>({});
  const [procesando, setProcesando] = useState<string | null>(null);
  const [accionError, setAccionError] = useState<string | null>(null);

  useEffect(() => {
    let cancelado = false;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return () => {
        cancelado = true;
      };
    }
    const authToken = token;

    async function cargar() {
      try {
        const datosEmpresa = await pedir<Empresa>(
          `/empresas/${empresaId}`,
          authToken,
        );
        if (cancelado) return;
        setEmpresa(datosEmpresa);
        if (!esSupervisor(datosEmpresa.roles)) {
          setError("No tienes rol de supervisor para ver este panel.");
          return;
        }
        const datos = await pedir<EvaluacionOut[]>(
          `/empresas/${empresaId}/evaluaciones`,
          authToken,
        );
        if (!cancelado) setEvaluaciones(datos);
      } catch (err) {
        if (cancelado) return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (err instanceof ApiError && err.status === 403) {
          setError("No tienes permiso para ver las evaluaciones de esta empresa.");
          return;
        }
        setError("No se pudo cargar el panel de supervisión.");
      } finally {
        if (!cancelado) setCargando(false);
      }
    }

    void cargar();
    return () => {
      cancelado = true;
    };
  }, [empresaId, router]);

  async function aplicarFiltro() {
    const token = getToken();
    if (!token) return;
    setCargando(true);
    setError(null);
    try {
      const query = estadoFiltro ? `?estado=${encodeURIComponent(estadoFiltro)}` : "";
      const datos = await pedir<EvaluacionOut[]>(
        `/empresas/${empresaId}/evaluaciones${query}`,
        token,
      );
      setEvaluaciones(datos);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo filtrar el panel.",
      );
    } finally {
      setCargando(false);
    }
  }

  async function revisar(id: string, decision: "aprobar" | "rechazar") {
    if (procesando) return;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setProcesando(id);
    setAccionError(null);
    try {
      const response = await apiFetch(
        `/empresas/${empresaId}/evaluaciones/${id}/revision`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            decision,
            comentario: comentarios[id]?.trim() || null,
          }),
        },
      );
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as
          | { detail?: string }
          | null;
        throw new Error(body?.detail ?? "No se pudo registrar la revisión.");
      }
      const actualizada = (await response.json()) as EvaluacionOut;
      setEvaluaciones((prev) =>
        prev.map((item) => (item.id === id ? actualizada : item)),
      );
    } catch (err) {
      setAccionError(
        err instanceof Error ? err.message : "No se pudo registrar la revisión.",
      );
    } finally {
      setProcesando(null);
    }
  }

  if (cargando) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
        <p className="text-zinc-600">Cargando el panel del supervisor...</p>
      </main>
    );
  }

  return (
    <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
      <header>
        <div className="flex items-center justify-between gap-3">
          <Link
            href={`/empresas/${empresaId}`}
            className="text-sm font-medium text-zinc-600 hover:text-zinc-950"
          >
            ← Volver al panel
          </Link>
          <LogoutButton />
        </div>
        <BrandText className="mt-4 text-xs uppercase tracking-[0.18em] text-zinc-500" />
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
          Panel del supervisor · evaluaciones del asistente
        </h1>
        <p className="mt-1 text-sm text-zinc-600">
          {empresa?.razon_social ?? ""} · propuestas evaluadas con semántica
          provisional v0. Aprobar no activa `verificado: true`.
        </p>
      </header>

      {error ? (
        <section
          role="alert"
          className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900"
        >
          {error}
        </section>
      ) : null}

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-full max-w-xs space-y-1.5">
            <label htmlFor="estado" className="text-sm font-medium text-zinc-800">
              Estado
            </label>
            <select
              id="estado"
              data-testid="filtro-estado"
              value={estadoFiltro}
              onChange={(event) => setEstadoFiltro(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            >
              <option value="">Todos</option>
              {Object.entries(ESTADO_EVALUACION_LABEL).map(([valor, texto]) => (
                <option key={valor} value={valor}>
                  {texto}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            data-testid="aplicar-filtro"
            onClick={() => void aplicarFiltro()}
            className="rounded-lg bg-zinc-950 px-4 py-2 text-sm font-semibold text-white hover:bg-zinc-800"
          >
            Filtrar
          </button>
        </div>
        {accionError ? (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {accionError}
          </p>
        ) : null}
      </section>

      <section className="mt-6 space-y-4">
        {evaluaciones.length === 0 ? (
          <p className="rounded-2xl border border-zinc-200 bg-white p-6 text-sm text-zinc-600">
            No hay evaluaciones registradas para este filtro.
          </p>
        ) : (
          evaluaciones.map((evaluacion) => (
            <article
              key={evaluacion.id}
              data-testid="evaluacion-supervisor"
              className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex rounded-full bg-zinc-950 px-2.5 py-0.5 text-xs font-semibold text-white">
                  {ACCION_EVALUACION[evaluacion.accion] ?? evaluacion.accion}
                </span>
                <span
                  className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${ESTADO_CLASS[evaluacion.estado] ?? "border-zinc-200 bg-zinc-100 text-zinc-700"}`}
                >
                  {ESTADO_EVALUACION_LABEL[evaluacion.estado] ?? evaluacion.estado}
                </span>
                <span className="text-xs text-zinc-500">
                  {evaluacion.autor_nombre ?? evaluacion.autor_email ?? "Especialista"}{" "}
                  · {fechaHora(evaluacion.creado_en)} · v{evaluacion.version_semantica}
                </span>
              </div>

              <p className="mt-3 text-sm font-semibold text-zinc-950">
                Consulta: {evaluacion.pregunta ?? "—"}
              </p>
              <p className="mt-2 whitespace-pre-wrap rounded-xl border border-zinc-200 bg-zinc-50 p-3 text-sm text-zinc-800">
                {textoRespuestaEvaluada(evaluacion)}
              </p>
              {evaluacion.comentario_autor ? (
                <p className="mt-2 text-xs text-zinc-600">
                  Comentario del especialista: {evaluacion.comentario_autor}
                </p>
              ) : null}

              {evaluacion.ultima_decision ? (
                <div className="mt-3 rounded-xl border border-zinc-200 bg-zinc-50 px-4 py-3 text-xs text-zinc-700">
                  <p>
                    Revisado por{" "}
                    {evaluacion.ultimo_supervisor_nombre ?? "supervisor"} ·{" "}
                    {evaluacion.ultima_decision === "aprobar"
                      ? "Aprobado"
                      : "Rechazado"}{" "}
                    · {fechaHora(evaluacion.ultima_revision_en)}
                  </p>
                  {evaluacion.ultimo_comentario_supervisor ? (
                    <p className="mt-1">
                      Comentario: {evaluacion.ultimo_comentario_supervisor}
                    </p>
                  ) : null}
                </div>
              ) : null}

              {evaluacion.estado === "pendiente_revision" ? (
                <div className="mt-4">
                  <label
                    htmlFor={`comentario-${evaluacion.id}`}
                    className="text-xs font-medium text-zinc-700"
                  >
                    Comentario del supervisor
                  </label>
                  <textarea
                    id={`comentario-${evaluacion.id}`}
                    data-testid={`comentario-${evaluacion.id}`}
                    value={comentarios[evaluacion.id] ?? ""}
                    onChange={(event) =>
                      setComentarios((prev) => ({
                        ...prev,
                        [evaluacion.id]: event.target.value,
                      }))
                    }
                    rows={2}
                    maxLength={2000}
                    className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
                  />
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      type="button"
                      data-testid={`aprobar-${evaluacion.id}`}
                      disabled={procesando === evaluacion.id}
                      onClick={() => void revisar(evaluacion.id, "aprobar")}
                      className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      Aprobar
                    </button>
                    <button
                      type="button"
                      data-testid={`rechazar-${evaluacion.id}`}
                      disabled={procesando === evaluacion.id}
                      onClick={() => void revisar(evaluacion.id, "rechazar")}
                      className="rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      Rechazar
                    </button>
                  </div>
                </div>
              ) : null}
            </article>
          ))
        )}
      </section>
    </main>
  );
}

export default function EvaluacionesPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
          <p className="text-zinc-600">Cargando el panel del supervisor...</p>
        </main>
      }
    >
      <SupervisorPanel />
    </Suspense>
  );
}
