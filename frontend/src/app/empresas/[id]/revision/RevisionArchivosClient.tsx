"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { apiErrorMessage, apiFetch } from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";

type ArchivoRevision = {
  id: string;
  empresa_id: string;
  owner_id: string;
  owner_nombre: string;
  creado_en: string;
  extension: string;
  size_bytes: number;
  sha256: string;
  nombre_original: string | null;
  estado: string;
  revision_estado: string;
  motivo: string | null;
  revisor_comentario: string | null;
};

function tamano(bytes: number): string {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${Math.ceil(bytes / 1024)} KB`;
}

export default function RevisionArchivosClient() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const [archivos, setArchivos] = useState<ArchivoRevision[]>([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [comentarios, setComentarios] = useState<Record<string, string>>({});
  const [accion, setAccion] = useState<string | null>(null);

  async function cargar(): Promise<void> {
    const token = getToken();
    if (!token) return;
    setCargando(true);
    try {
      const response = await apiFetch(
        `/empresas/${empresaId}/revision/archivos?pendientes=true`,
        { headers: { Authorization: `Bearer ${token}` } },
      );
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudo cargar la cola."));
        return;
      }
      setArchivos((await response.json()) as ArchivoRevision[]);
      setError(null);
    } catch {
      setError("No se pudo conectar con la API.");
    } finally {
      setCargando(false);
    }
  }

  useEffect(() => {
    void cargar();
  }, [empresaId]);

  async function accionPost(
    archivo: ArchivoRevision,
    ruta: string,
    cuerpo: Record<string, unknown> | null,
  ): Promise<void> {
    const token = getToken();
    if (!token) return;
    setAccion(archivo.id);
    try {
      const response = await apiFetch(
        `/revision/archivos/${archivo.id}/${ruta}?empresa_id=${empresaId}`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            ...cuerpo,
            comentario: comentarios[archivo.id] ?? null,
          }),
        },
      );
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudo completar la acción."));
        return;
      }
      await cargar();
    } catch {
      setError("No se pudo completar la acción.");
    } finally {
      setAccion(null);
    }
  }

  async function descargar(archivo: ArchivoRevision): Promise<void> {
    const token = getToken();
    if (!token) return;
    try {
      const response = await apiFetch(
        `/revision/archivos/${archivo.id}/descargar?empresa_id=${empresaId}`,
        { headers: { Authorization: `Bearer ${token}` } },
      );
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudo abrir el archivo."));
        return;
      }
      const url = URL.createObjectURL(await response.blob());
      window.open(url, "_blank", "noreferrer");
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch {
      setError("No se pudo abrir el archivo.");
    }
  }

  function preparar(archivo: ArchivoRevision): void {
    const titulo = window.prompt("Título para el corpus (pendiente de verificación):");
    if (!titulo) return;
    void accionPost(archivo, "preparar-ingesta", {
      nivel: 2,
      tipo: "documento_aprobado",
      titulo,
    });
  }

  function enviar(event: FormEvent, archivo: ArchivoRevision): void {
    event.preventDefault();
    void accionPost(archivo, "comentar", null);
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
        <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
          Revisión de archivos
        </h1>
        <p className="mt-1 text-sm text-zinc-600">
          Solo archivos subidos por especialistas. Aprobar no verifica ni publica
          en el corpus; la verificación humana es independiente.
        </p>
      </header>

      {error ? (
        <p role="alert" className="mt-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <section className="mt-6 space-y-3" data-testid="cola-revision">
        {cargando ? (
          <p className="text-sm text-zinc-600">Cargando cola…</p>
        ) : archivos.length === 0 ? (
          <p className="rounded-2xl border border-zinc-200 bg-white p-6 text-sm text-zinc-600">
            No hay archivos de especialistas pendientes de revisión.
          </p>
        ) : (
          archivos.map((archivo) => (
            <article
              key={archivo.id}
              data-testid="archivo-revision"
              className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="font-semibold text-zinc-950">
                    {archivo.nombre_original ?? `documento${archivo.extension}`}
                  </p>
                  <p className="mt-1 text-xs text-zinc-500">
                    {archivo.owner_nombre} · {new Date(archivo.creado_en).toLocaleString("es-PE")}
                    {" · "}
                    {tamano(archivo.size_bytes)} · {archivo.extension}
                  </p>
                  <p className="mt-1 break-all text-xs text-zinc-400">
                    sha256 {archivo.sha256}
                  </p>
                </div>
                <span className="rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
                  {archivo.revision_estado}
                </span>
              </div>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-testid="ver-archivo"
                  onClick={() => void descargar(archivo)}
                  className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-semibold text-zinc-700 hover:bg-zinc-100"
                >
                  Ver archivo
                </button>
                <button
                  type="button"
                  data-testid="aprobar-archivo"
                  disabled={accion === archivo.id}
                  onClick={() => void accionPost(archivo, "aprobar", null)}
                  className="rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-semibold text-white hover:bg-zinc-800 disabled:opacity-60"
                >
                  Aprobar
                </button>
                <button
                  type="button"
                  data-testid="preparar-ingesta"
                  onClick={() => preparar(archivo)}
                  className="rounded-lg border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-800 hover:bg-sky-100"
                >
                  Preparar ingesta
                </button>
                <form onSubmit={(event) => enviar(event, archivo)} className="flex items-center gap-2">
                  <input
                    aria-label="Motivo de rechazo"
                    placeholder="Motivo de rechazo"
                    value={comentarios[archivo.id] ?? ""}
                    onChange={(event) =>
                      setComentarios((prev) => ({ ...prev, [archivo.id]: event.target.value }))
                    }
                    className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs"
                  />
                  <button
                    type="submit"
                    data-testid="rechazar-archivo"
                    className="rounded-lg border border-red-300 bg-red-50 px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-100"
                  >
                    Rechazar
                  </button>
                </form>
              </div>
            </article>
          ))
        )}
      </section>
    </main>
  );
}
