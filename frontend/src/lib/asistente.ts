export const ROLES_ASISTENTE = [
  "admin",
  "especialista",
  "revisor",
  "cliente",
] as const;

export type ModoAsistente =
  | "redactado"
  | "extractivo"
  | "abstencion"
  | "enlace"
  | "cronograma";

export type CitaAsistente = {
  fragmento_id: string;
  chunk_id: number;
  fuente_id: string;
  titulo: string;
  numero: string | null;
  nivel: number;
  nivel_etiqueta: string;
  referencia: string | null;
  tema: string | null;
  postura: string | null;
  url_oficial: string | null;
  es_prueba: boolean;
  cita_textual: string;
  origen?: "corpus" | "web" | string;
};

export type FragmentoUsado = {
  fragmento_id: string;
  chunk_id: number;
  fuente_id: string;
  nivel: number;
  nivel_etiqueta: string;
  numero: string | null;
  referencia: string | null;
  score: number;
};

export type NormalizacionConsulta = {
  texto_entendido: string;
  mostrar_entendimiento: boolean;
  confianza: "alta" | "baja" | string;
  cambio: boolean;
  requiere_confirmacion: boolean;
  sugerencia: string | null;
  no_reconocidas: string[];
  candidatas: string[];
};

export type RespuestaAsistente = {
  consulta_ia_id?: string | null;
  conversacion_id?: string | null;
  respuesta: string;
  citas: CitaAsistente[];
  conflicto: boolean;
  abstencion: boolean;
  motivo_abstencion: string | null;
  modo: ModoAsistente;
  motivo_modo: string | null;
  fragmentos_usados: FragmentoUsado[];
  normalizacion?: NormalizacionConsulta | null;
};

export type FuenteCorpus = {
  id: string;
  titulo: string;
  nivel: number;
  nivel_etiqueta: string;
  numero: string | null;
  vigente_desde: string | null;
  vigente_hasta: string | null;
  es_prueba: boolean;
  cantidad_fragmentos: number;
};

export const MODO_LABEL: Record<ModoAsistente, string> = {
  redactado: "Redactado",
  extractivo: "Extractivo",
  abstencion: "Abstención",
  enlace: "Enlace encontrado",
  cronograma: "Cronograma vigente",
};

export const MOTIVO_ABSTENCION_TEXTO: Record<string, string> = {
  SIN_FRAGMENTOS: "No hay fragmentos vigentes y citables para responder.",
  EVIDENCIA_BAJA: "La evidencia recuperada no alcanza el umbral mínimo.",
  VALIDACION_FALLIDA:
    "No se pudo validar la respuesta y sus citas; se omite por seguridad.",
  MODELO_NO_DISPONIBLE: "El asistente no está disponible en este momento.",
  MODELO_TIMEOUT: "El asistente agotó el tiempo de respuesta.",
  ENLACE_NO_ENCONTRADO:
    "No se encontró un enlace oficial para esa sección; no se inventó ninguna URL.",
  CRONOGRAMA_NO_DISPONIBLE:
    "No se pudo obtener el cronograma oficial vigente; no se inventaron fechas.",
  PERIODO_NO_COINCIDE:
    "La fuente oficial muestra otro período; no se usaron esas fechas.",
  CONFIRMACION_REQUERIDA:
    "La consulta necesita confirmación antes de aplicar una corrección.",
  CONSULTA_NO_ENTENDIDA:
    "No se reconoció la consulta; no se inventó ninguna equivalencia.",
};

export const MOTIVO_MODO_TEXTO: Record<string, string> = {
  VALIDACION_FALLIDA:
    "La redacción no pasó la validación de citas; se muestran fragmentos literales.",
  MODELO_TIMEOUT:
    "El modelo agotó el tiempo de respuesta; se muestran fragmentos literales.",
  MODELO_NO_DISPONIBLE:
    "El modelo no estaba disponible; se muestran fragmentos literales.",
};

export const NIVEL_CLASS: Record<number, string> = {
  1: "border-emerald-200 bg-emerald-50 text-emerald-800",
  2: "border-sky-200 bg-sky-50 text-sky-800",
  3: "border-indigo-200 bg-indigo-50 text-indigo-800",
  4: "border-violet-200 bg-violet-50 text-violet-800",
  5: "border-zinc-200 bg-zinc-100 text-zinc-700",
};

export function puedeUsarAsistente(roles: string[]): boolean {
  return roles.some((rol) =>
    ROLES_ASISTENTE.includes(rol as (typeof ROLES_ASISTENTE)[number]),
  );
}

export function textoMotivoAbstencion(motivo: string | null): string {
  if (!motivo) return "No se encontró evidencia suficiente para responder.";
  return MOTIVO_ABSTENCION_TEXTO[motivo] ?? `Motivo: ${motivo}.`;
}

export function textoMotivoModo(motivo: string | null): string {
  if (!motivo) return "";
  return MOTIVO_MODO_TEXTO[motivo] ?? `Motivo: ${motivo}.`;
}
