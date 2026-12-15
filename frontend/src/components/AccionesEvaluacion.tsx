"use client";

import { useState } from "react";

import { apiFetch } from "@/lib/api";
import {
  type AccionEvaluacion,
  type EvaluacionOut,
  ACCION_EVALUACION,
  ESTADO_EVALUACION_LABEL,
} from "@/lib/evaluaciones";
import { clearToken, getToken } from "@/lib/auth";
import { useRouter } from "next/navigation";

// Semántica provisional v0: «Guardar» y «Cargar» expresan lo mismo (visto
// bueno del especialista y envío a revisión) y su diferencia definitiva sigue
// pendiente de confirmación. Por ahora la UI muestra un solo botón para no
// duplicar la misma acción; la API sigue aceptando ambos valores.
const BOTONES: AccionEvaluacion[] = ["guardar", "borrar", "corregir"];

type Props = {
  empresaId: string;
  consultaId?: string | null;
  versionSemantica?: string | null;
  onEvaluada?: (evaluacion: EvaluacionOut) => void;
};

export function AccionesEvaluacion({
  empresaId,
  consultaId,
  versionSemantica = "v0",
  onEvaluada,
}: Props) {
  const router = useRouter();
  const [corrigiendo, setCorrigiendo] = useState(false);
  const [textoCorregido, setTextoCorregido] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resultado, setResultado] = useState<EvaluacionOut | null>(null);

  if (!consultaId) return null;

  async function enviar(accion: AccionEvaluacion) {
    if (enviando) return;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    const body: Record<string, string> = { accion };
    if (accion === "corregir") {
      if (!textoCorregido.trim()) {
        setError("Escribe la versión correcta antes de enviar la corrección.");
        return;
      }
      body.texto_corregido = textoCorregido.trim();
    }

    setEnviando(true);
    setError(null);
    try {
      const response = await apiFetch(
        `/empresas/${empresaId}/consultas/${consultaId}/evaluaciones`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify(body),
        },
      );
      if (response.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        const detail = (await response.json().catch(() => null)) as
          | { detail?: string }
          | null;
        throw new Error(detail?.detail ?? "No se pudo guardar la evaluación.");
      }
      const evaluacion = (await response.json()) as EvaluacionOut;
      setResultado(evaluacion);
      setCorrigiendo(false);
      onEvaluada?.(evaluacion);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo guardar la evaluación.",
      );
    } finally {
      setEnviando(false);
    }
  }

  if (resultado) {
    return (
      <section
        data-testid="evaluacion-response"
        className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
      >
        <p className="font-semibold">
          {ACCION_EVALUACION[resultado.accion]} registrado ·{" "}
          {ESTADO_EVALUACION_LABEL[resultado.estado] ?? resultado.estado}
        </p>
        <p className="mt-1 text-xs">
          Semántica provisional {resultado.version_semantica}. Enviamos la
          propuesta al supervisor; no publica conocimiento por sí sola.
        </p>
      </section>
    );
  }

  return (
    <section
      data-testid="acciones-evaluacion"
      className="mt-4 rounded-xl border border-zinc-200 bg-zinc-50 px-4 py-3"
    >
      <p className="text-xs text-zinc-600">
        Evaluación del especialista · semántica provisional {versionSemantica}.
        Guardar envía a revisión, Borrar desaprueba con borrado lógico y
        Corregir conserva la versión anterior.
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        {BOTONES.map((accion) => (
          <button
            key={accion}
            type="button"
            data-testid={`evaluar-${accion}`}
            disabled={enviando}
            onClick={() => {
              if (accion === "corregir") setCorrigiendo((prev) => !prev);
              else void enviar(accion);
            }}
            className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-semibold text-zinc-800 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {ACCION_EVALUACION[accion]}
          </button>
        ))}
      </div>
      {corrigiendo ? (
        <div className="mt-3">
          <label
            htmlFor="texto-corregido"
            className="text-xs font-medium text-zinc-700"
          >
            Versión correcta propuesta
          </label>
          <textarea
            id="texto-corregido"
            data-testid="texto-corregido"
            value={textoCorregido}
            onChange={(event) => setTextoCorregido(event.target.value)}
            rows={4}
            maxLength={10000}
            className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            placeholder="Escribe la respuesta corregida para revisión..."
          />
          <button
            type="button"
            data-testid="enviar-correccion"
            disabled={enviando || !textoCorregido.trim()}
            onClick={() => void enviar("corregir")}
            className="mt-2 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-semibold text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            Enviar corrección a revisión
          </button>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="mt-2 text-xs text-red-600">
          {error}
        </p>
      ) : null}
    </section>
  );
}
