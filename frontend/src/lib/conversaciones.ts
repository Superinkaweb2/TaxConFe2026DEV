import type { RespuestaAsistente } from "@/lib/asistente";

export type Conversacion = {
  id: string;
  empresa_id: string;
  titulo: string;
  creada_en: string;
  actualizada_en: string;
};

export type PaginaConversaciones = {
  items: Conversacion[];
  total: number;
  limit: number;
  offset: number;
};

export type MensajeGuardado = {
  id: string;
  pregunta: string | null;
  respuesta: RespuestaAsistente;
  creado_en: string;
};

export type PaginaMensajes = {
  conversacion: Conversacion;
  items: MensajeGuardado[];
  total: number;
  limit: number;
  offset: number;
};

export const LIMITE_CONVERSACIONES = 50;
export const LIMITE_MENSAJES = 100;
export const TITULO_CONVERSACION_MAX = 120;

/** Reconstruye la respuesta guardada sin llamar al LLM ni a la web. */
export function respuestaDesdeGuardado(
  mensaje: MensajeGuardado,
): RespuestaAsistente {
  const guardada = mensaje.respuesta;
  return {
    ...guardada,
    consulta_ia_id: mensaje.id,
    respuesta:
      typeof guardada?.respuesta === "string" ? guardada.respuesta : "",
    citas: Array.isArray(guardada?.citas) ? guardada.citas : [],
    conflicto: Boolean(guardada?.conflicto),
    abstencion: Boolean(guardada?.abstencion),
    motivo_abstencion: guardada?.motivo_abstencion ?? null,
    modo: guardada?.modo ?? "abstencion",
    motivo_modo: guardada?.motivo_modo ?? null,
    fragmentos_usados: Array.isArray(guardada?.fragmentos_usados)
      ? guardada.fragmentos_usados
      : [],
    normalizacion: guardada?.normalizacion ?? null,
  };
}
