export const ACCION_EVALUACION = {
  guardar: "Guardar",
  cargar: "Cargar",
  borrar: "Borrar",
  corregir: "Corregir",
} as const;

export type AccionEvaluacion = keyof typeof ACCION_EVALUACION;

export const ESTADO_EVALUACION_LABEL: Record<string, string> = {
  pendiente_revision: "Pendiente de revisión",
  aprobada: "Aprobada",
  rechazada: "Rechazada",
  desaprobada: "Desaprobada (borrado lógico)",
};

export type EvaluacionOut = {
  id: string;
  empresa_id: string;
  consulta_ia_id: string;
  autor_id: string;
  autor_nombre: string | null;
  autor_email: string | null;
  accion: AccionEvaluacion;
  estado: string;
  respuesta_snapshot: Record<string, unknown>;
  texto_corregido: string | null;
  comentario_autor: string | null;
  version_semantica: string;
  creado_en: string;
  pregunta: string | null;
  ultima_decision: "aprobar" | "rechazar" | null;
  ultimo_comentario_supervisor: string | null;
  ultimo_supervisor_id: string | null;
  ultimo_supervisor_nombre: string | null;
  ultima_revision_en: string | null;
};

export function textoRespuestaEvaluada(evaluacion: EvaluacionOut): string {
  if (evaluacion.texto_corregido) return evaluacion.texto_corregido;
  const respuesta = evaluacion.respuesta_snapshot?.respuesta;
  return typeof respuesta === "string" ? respuesta : "";
}

export function esEspecialista(roles: string[]): boolean {
  return roles.includes("especialista");
}

export function esSupervisor(roles: string[]): boolean {
  return roles.some((rol) =>
    ["revisor", "admin", "superadmin"].includes(rol),
  );
}
