export const SEVERIDADES = ["roja", "ambar", "verde"] as const;
export const ESTADOS = [
  "abierta",
  "en_revision",
  "resuelta",
  "descartada",
  "obsoleta",
] as const;

export type Severidad = (typeof SEVERIDADES)[number];
export type EstadoAlerta = (typeof ESTADOS)[number];
export type EstadoDestino = Exclude<EstadoAlerta, "obsoleta">;

export const ROLES_ALERTAS = ["admin", "especialista", "revisor"] as const;
const ROLES_RESOLUCION = ["admin", "revisor"] as const;

export const SEVERIDAD_LABEL: Record<Severidad, string> = {
  roja: "Roja",
  ambar: "Ámbar",
  verde: "Verde",
};

export const ESTADO_LABEL: Record<EstadoAlerta, string> = {
  abierta: "Abierta",
  en_revision: "En revisión",
  resuelta: "Resuelta",
  descartada: "Descartada",
  obsoleta: "Obsoleta",
};

export const SEVERIDAD_CLASS: Record<Severidad, string> = {
  roja: "border-red-200 bg-red-50 text-red-800",
  ambar: "border-amber-200 bg-amber-50 text-amber-800",
  verde: "border-emerald-200 bg-emerald-50 text-emerald-800",
};

export const ESTADO_CLASS: Record<EstadoAlerta, string> = {
  abierta: "border-red-200 bg-red-50 text-red-800",
  en_revision: "border-sky-200 bg-sky-50 text-sky-800",
  resuelta: "border-emerald-200 bg-emerald-50 text-emerald-800",
  descartada: "border-zinc-200 bg-zinc-100 text-zinc-700",
  obsoleta: "border-zinc-200 bg-zinc-50 text-zinc-500",
};

export type ReglaOmitida = {
  codigo: string;
  version?: number;
  motivo?: string;
};

export type CruceResumen = {
  padron_cargado?: boolean;
  reglas_omitidas?: ReglaOmitida[];
  [key: string]: unknown;
};

export type Cruce = {
  id: string;
  empresa_id: string;
  anio_mes: string;
  estado: string;
  version_motor: string;
  cargas_usadas: Array<Record<string, unknown>>;
  resumen: CruceResumen;
  creado_en: string | null;
};

export type Alerta = {
  id: number;
  empresa_id: string;
  anio_mes: string;
  regla_codigo: string;
  regla_version: number;
  severidad: Severidad;
  estado: EstadoAlerta;
  clave: string;
  comprobante_id: number | null;
  detalle: Record<string, unknown>;
  run_id: string | null;
  creada_en: string | null;
};

export type AlertaListResponse = {
  items: Alerta[];
  total: number;
  limit: number;
  offset: number;
};

export type AlertaResumen = {
  empresa_id: string;
  anio_mes: string | null;
  total: number;
  por_severidad: Record<string, number>;
  por_estado: Record<string, number>;
  por_regla: Record<string, number>;
};

export type Transicion = {
  estado: EstadoDestino;
  label: string;
  requiereMotivo: boolean;
  roles: readonly string[];
};

const MESES = [
  "enero",
  "febrero",
  "marzo",
  "abril",
  "mayo",
  "junio",
  "julio",
  "agosto",
  "septiembre",
  "octubre",
  "noviembre",
  "diciembre",
];

export function puedeVerAlertas(roles: string[]): boolean {
  return roles.some((rol) => ROLES_ALERTAS.includes(rol as (typeof ROLES_ALERTAS)[number]));
}

export function etiquetaPeriodo(anioMes: string): string {
  if (!/^\d{6}$/.test(anioMes)) return anioMes;
  const anio = Number(anioMes.slice(0, 4));
  const mes = Number(anioMes.slice(4, 6));
  const nombre = MESES[mes - 1];
  return nombre ? `${nombre} ${anio}` : anioMes;
}

export function fechaHora(value: string | null): string {
  if (!value) return "—";
  const fecha = new Date(value);
  if (Number.isNaN(fecha.getTime())) return value;
  return new Intl.DateTimeFormat("es-PE", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(fecha);
}

export function transicionesDisponibles(
  estado: EstadoAlerta,
  roles: string[],
): Transicion[] {
  const permitidas: Transicion[] = [];

  if (estado === "abierta" || estado === "en_revision") {
    permitidas.push({
      estado: "en_revision",
      label: "Enviar a revisión",
      requiereMotivo: false,
      roles: ROLES_ALERTAS,
    });
  }
  if (estado === "en_revision") {
    permitidas.push({
      estado: "abierta",
      label: "Devolver a abierta",
      requiereMotivo: false,
      roles: ROLES_ALERTAS,
    });
  }
  if (estado === "abierta" || estado === "en_revision") {
    permitidas.push(
      {
        estado: "resuelta",
        label: "Resolver",
        requiereMotivo: true,
        roles: ROLES_RESOLUCION,
      },
      {
        estado: "descartada",
        label: "Descartar",
        requiereMotivo: true,
        roles: ROLES_RESOLUCION,
      },
    );
  }
  if (estado === "resuelta" || estado === "descartada") {
    permitidas.push({
      estado: "abierta",
      label: "Reabrir",
      requiereMotivo: true,
      roles: ROLES_RESOLUCION,
    });
  }

  return permitidas.filter(
    (transicion) =>
      transicion.estado !== estado &&
      transicion.roles.some((rol) => roles.includes(rol)),
  );
}
