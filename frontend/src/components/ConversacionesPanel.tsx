"use client";

import { type FormEvent, useState } from "react";

import {
  type Conversacion,
  TITULO_CONVERSACION_MAX,
} from "@/lib/conversaciones";

type Props = {
  conversaciones: Conversacion[];
  total: number;
  activaId: string | null;
  cargando: boolean;
  cargandoMas: boolean;
  error: string | null;
  deshabilitado: boolean;
  onNueva: () => void;
  onAbrir: (conversacion: Conversacion) => void;
  onRenombrar: (id: string, titulo: string) => Promise<string | null>;
  onEliminar: (id: string) => Promise<string | null>;
  onCargarMas: () => void;
};

export function ConversacionesPanel({
  conversaciones,
  total,
  activaId,
  cargando,
  cargandoMas,
  error,
  deshabilitado,
  onNueva,
  onAbrir,
  onRenombrar,
  onEliminar,
  onCargarMas,
}: Props) {
  const [renombrandoId, setRenombrandoId] = useState<string | null>(null);
  const [tituloEdicion, setTituloEdicion] = useState("");
  const [porEliminarId, setPorEliminarId] = useState<string | null>(null);
  const [errorAccion, setErrorAccion] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);

  function iniciarRenombre(conversacion: Conversacion) {
    setErrorAccion(null);
    setPorEliminarId(null);
    setRenombrandoId(conversacion.id);
    setTituloEdicion(conversacion.titulo);
  }

  async function guardarRenombre(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!renombrandoId || ocupado) return;
    const titulo = tituloEdicion.trim();
    if (!titulo) {
      setErrorAccion("El título no puede estar vacío.");
      return;
    }
    setOcupado(true);
    setErrorAccion(null);
    const error = await onRenombrar(renombrandoId, titulo);
    setOcupado(false);
    if (error) {
      setErrorAccion(error);
      return;
    }
    setRenombrandoId(null);
    setTituloEdicion("");
  }

  async function confirmarEliminar(id: string) {
    if (ocupado) return;
    setOcupado(true);
    setErrorAccion(null);
    const error = await onEliminar(id);
    setOcupado(false);
    if (error) {
      setErrorAccion(error);
      return;
    }
    setPorEliminarId(null);
  }

  return (
    <aside
      data-testid="conversaciones-panel"
      aria-label="Conversaciones"
      className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm lg:sticky lg:top-8 lg:self-start"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-950">
          Conversaciones
        </h2>
        <span className="text-xs tabular-nums text-zinc-500">{total}</span>
      </div>
      <button
        type="button"
        data-testid="nueva-conversacion"
        onClick={onNueva}
        disabled={deshabilitado}
        className="mt-3 w-full rounded-xl bg-zinc-950 px-3 py-2 text-sm font-semibold text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
      >
        Nueva conversación
      </button>

      {error ? (
        <p role="alert" className="mt-3 text-xs text-red-600">
          {error}
        </p>
      ) : null}
      {errorAccion ? (
        <p role="alert" className="mt-3 text-xs text-red-600">
          {errorAccion}
        </p>
      ) : null}

      <div className="mt-3">
        {cargando ? (
          <p className="text-xs text-zinc-600">Cargando conversaciones...</p>
        ) : conversaciones.length === 0 ? (
          <p className="text-xs leading-5 text-zinc-600">
            Aún no tienes conversaciones guardadas. Empieza escribiendo una
            pregunta.
          </p>
        ) : (
          <ul className="space-y-1.5">
            {conversaciones.map((conversacion) => {
              const activa = conversacion.id === activaId;
              if (renombrandoId === conversacion.id) {
                return (
                  <li
                    key={conversacion.id}
                    className="rounded-xl border border-zinc-300 bg-zinc-50 p-2"
                  >
                    <form onSubmit={guardarRenombre}>
                      <label
                        htmlFor={`titulo-${conversacion.id}`}
                        className="sr-only"
                      >
                        Nuevo título
                      </label>
                      <input
                        id={`titulo-${conversacion.id}`}
                        data-testid="titulo-conversacion"
                        value={tituloEdicion}
                        onChange={(event) =>
                          setTituloEdicion(event.target.value)
                        }
                        maxLength={TITULO_CONVERSACION_MAX}
                        autoFocus
                        className="w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
                      />
                      <div className="mt-2 flex gap-2">
                        <button
                          type="submit"
                          data-testid="guardar-titulo"
                          disabled={ocupado}
                          className="rounded-lg bg-zinc-950 px-2.5 py-1 text-xs font-semibold text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          Guardar
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setRenombrandoId(null);
                            setErrorAccion(null);
                          }}
                          disabled={ocupado}
                          className="rounded-lg border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          Cancelar
                        </button>
                      </div>
                    </form>
                  </li>
                );
              }
              if (porEliminarId === conversacion.id) {
                return (
                  <li
                    key={conversacion.id}
                    className="rounded-xl border border-amber-200 bg-amber-50 p-3"
                  >
                    <p className="text-xs leading-5 text-amber-900">
                      ¿Eliminar «{conversacion.titulo}»? Dejará de mostrarse en
                      tu historial.
                    </p>
                    <div className="mt-2 flex gap-2">
                      <button
                        type="button"
                        data-testid="confirmar-eliminar"
                        onClick={() => void confirmarEliminar(conversacion.id)}
                        disabled={ocupado}
                        className="rounded-lg bg-red-700 px-2.5 py-1 text-xs font-semibold text-white hover:bg-red-800 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        Sí, eliminar
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setPorEliminarId(null);
                          setErrorAccion(null);
                        }}
                        disabled={ocupado}
                        className="rounded-lg border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        Cancelar
                      </button>
                    </div>
                  </li>
                );
              }
              return (
                <li
                  key={conversacion.id}
                  className={`rounded-xl border p-2 ${
                    activa
                      ? "border-zinc-950 bg-zinc-100"
                      : "border-zinc-200 bg-white"
                  }`}
                >
                  <button
                    type="button"
                    data-testid="abrir-conversacion"
                    aria-current={activa ? "true" : undefined}
                    onClick={() => onAbrir(conversacion)}
                    disabled={deshabilitado}
                    className="block w-full break-words text-left text-sm font-medium text-zinc-900 hover:text-zinc-950 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {conversacion.titulo}
                  </button>
                  <div className="mt-1.5 flex gap-2">
                    <button
                      type="button"
                      data-testid="renombrar-conversacion"
                      onClick={() => iniciarRenombre(conversacion)}
                      disabled={deshabilitado}
                      className="text-xs font-medium text-zinc-600 underline-offset-2 hover:text-zinc-950 hover:underline disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      Renombrar
                    </button>
                    <button
                      type="button"
                      data-testid="eliminar-conversacion"
                      onClick={() => {
                        setErrorAccion(null);
                        setRenombrandoId(null);
                        setPorEliminarId(conversacion.id);
                      }}
                      disabled={deshabilitado}
                      className="text-xs font-medium text-red-700 underline-offset-2 hover:text-red-900 hover:underline disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      Eliminar
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {conversaciones.length < total ? (
        <button
          type="button"
          onClick={onCargarMas}
          disabled={cargandoMas || deshabilitado}
          className="mt-3 w-full rounded-xl border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {cargandoMas ? "Cargando..." : "Cargar más conversaciones"}
        </button>
      ) : null}
    </aside>
  );
}
