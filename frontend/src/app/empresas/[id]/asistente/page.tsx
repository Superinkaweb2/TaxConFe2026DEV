"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  type FormEvent,
  Suspense,
  useEffect,
  useRef,
  useState,
} from "react";

import { AccionesEvaluacion } from "@/components/AccionesEvaluacion";
import { BrandText } from "@/components/BrandText";
import { ConversacionesPanel } from "@/components/ConversacionesPanel";
import { LogoutButton } from "@/components/LogoutButton";
import { apiFetch } from "@/lib/api";
import {
  type CitaAsistente,
  type FragmentoUsado,
  type FuenteCorpus,
  type RespuestaAsistente,
  MODO_LABEL,
  NIVEL_CLASS,
  puedeUsarAsistente,
  textoMotivoAbstencion,
  textoMotivoModo,
} from "@/lib/asistente";
import { clearToken, getToken } from "@/lib/auth";
import {
  type Conversacion,
  LIMITE_CONVERSACIONES,
  LIMITE_MENSAJES,
  type PaginaConversaciones,
  type PaginaMensajes,
  respuestaDesdeGuardado,
} from "@/lib/conversaciones";
import { esEspecialista } from "@/lib/evaluaciones";
import {
  citasDisponibles,
  numeroDeFragmento,
  segmentosConMarcadores,
} from "@/lib/marcadores";

type Empresa = {
  id: string;
  ruc: string;
  razon_social: string;
  roles: string[];
};

type Mensaje =
  | { id: string; rol: "usuario"; texto: string }
  | { id: string; rol: "asistente"; respuesta: RespuestaAsistente }
  | { id: string; rol: "error"; texto: string; reintentar?: string };

type ArchivoAdjunto = {
  id: string;
  estado: string;
  extension: string;
  size_bytes: number;
  nombre_original: string | null;
  motivo: string | null;
  conversacion_id: string;
};

const LIMITE_ARCHIVO_BYTES = 100 * 1024 * 1024;
const ESTADOS_ARCHIVO_FINAL = ["listo", "bloqueado", "error"];

function etiquetaEstadoArchivo(estado: string): string {
  const etiquetas: Record<string, string> = {
    subido: "Subido",
    escaneando: "Escaneando…",
    limpio: "Limpio",
    bloqueado: "Bloqueado por antivirus",
    listo: "Listo para consultar",
    error: "Error al procesar",
  };
  return etiquetas[estado] ?? estado;
}

function textoMotivoArchivo(motivo: string | null): string | null {
  if (!motivo) return null;
  const motivos: Record<string, string> = {
    fallo_escaneo: "No se pudo escanear el archivo",
    extraccion: "No se pudo extraer el texto",
    antivirus: "El antivirus bloqueó el archivo",
  };
  return motivos[motivo] ?? null;
}

const PREGUNTAS_SUGERIDAS = [
  "¿Qué acredita la ficha verde de prueba?",
  "¿Qué postura permite incluir la poda imaginaria en la ficha verde de prueba?",
  "¿Quiénes son los sujetos obligados según el artículo 2 del ejemplo del cartel verde imaginario?",
  "¿Qué comentario editorial hace el boletín sobre el Impuesto Verde de Ejemplo?",
] as const;

const MODO_CLASS: Record<string, string> = {
  redactado: "border-emerald-200 bg-emerald-50 text-emerald-800",
  extractivo: "border-sky-200 bg-sky-50 text-sky-800",
  abstencion: "border-amber-200 bg-amber-50 text-amber-800",
  enlace: "border-teal-200 bg-teal-50 text-teal-800",
  cronograma: "border-indigo-200 bg-indigo-50 text-indigo-800",
};

const CONTENEDOR_ASISTENTE = "mx-auto w-full max-w-6xl px-4 sm:px-6";
const REINTENTOS_MAX = 3;
const ESPERA_REINTENTO_MS = 20_000;
const HISTORIAL_STORAGE_KEY = "taxconfe.historial-abierto";
const ROLES_FUENTES = ["admin", "especialista", "revisor"] as const;

function mapearMensajesGuardados(items: PaginaMensajes["items"]): Mensaje[] {
  const resultado: Mensaje[] = [];
  for (const item of items) {
    if (item.pregunta) {
      resultado.push({
        id: `guardado-${item.id}-pregunta`,
        rol: "usuario",
        texto: item.pregunta,
      });
    }
    resultado.push({
      id: `guardado-${item.id}-respuesta`,
      rol: "asistente",
      respuesta: respuestaDesdeGuardado(item),
    });
  }
  return resultado;
}

class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function esErrorRed(err: unknown): boolean {
  // Error de red del navegador: no hay respuesta HTTP. Si no fue una
  // cancelación, casi siempre es el arranque en frío del backend.
  if (err instanceof DOMException && err.name === "AbortError") return false;
  if (err instanceof TypeError) return true;
  return (
    err instanceof Error &&
    /failed to fetch|networkerror|network request failed|load failed/i.test(
      err.message,
    )
  );
}

function esErrorCalentando(err: unknown): boolean {
  // Arranque en frío del modelo: timeout o pasarela sin disponibilidad (408,
  // 503, 504) y también error de red sin cancelar.
  if (err instanceof ApiError) return [408, 503, 504].includes(err.status);
  return esErrorRed(err);
}

function mensajeErrorConsulta(err: unknown): string {
  if (err instanceof ApiError) {
    if (esErrorCalentando(err)) {
      return "El modelo no terminó de arrancar a tiempo. Espera unos minutos y vuelve a intentar.";
    }
    if (err.status === 500) {
      return "El asistente tuvo un error interno (500). Vuelve a intentarlo en unos momentos.";
    }
    if (err.status === 404) {
      return "La conversación ya no está disponible. Crea una nueva conversación.";
    }
    if (err.status === 400 || err.status === 422) {
      return err.message && err.message !== "La API devolvió un error."
        ? err.message
        : "La consulta no es válida. Revisa la pregunta e inténtalo de nuevo.";
    }
    return `No se pudo completar la consulta (error ${err.status}). Inténtalo de nuevo más tarde.`;
  }
  if (esErrorRed(err)) {
    return "No se pudo conectar con el asistente: la red falló durante el arranque del modelo. Vuelve a intentarlo.";
  }
  return "No se pudo conectar con el asistente. Revisa tu conexión e inténtalo de nuevo.";
}

function esperar(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const alCancelar = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", alCancelar);
      resolve();
    }, ms);
    signal.addEventListener("abort", alCancelar, { once: true });
  });
}

async function leerDetalleError(response: Response): Promise<string | null> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail?: unknown }).detail;
      if (typeof detail === "string") return detail;
      if (Array.isArray(detail)) {
        return detail
          .map((item) => {
            if (item && typeof item === "object" && "msg" in item) {
              return String((item as { msg?: unknown }).msg);
            }
            return String(item);
          })
          .join(" ");
      }
    }
  } catch {
    // Respuesta sin JSON: se usa el mensaje genérico.
  }
  return null;
}

async function pedir<T>(
  ruta: string,
  token: string,
  signal?: AbortSignal,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  const response = await apiFetch(ruta, { ...init, headers, signal });
  if (!response.ok) {
    throw new ApiError(
      response.status,
      (await leerDetalleError(response)) ?? "La API devolvió un error.",
    );
  }
  return (await response.json()) as T;
}

function BadgeModo({ modo }: { modo: string }) {
  const etiqueta = MODO_LABEL[modo as keyof typeof MODO_LABEL] ?? modo;
  const clase =
    MODO_CLASS[modo] ?? "border-zinc-200 bg-zinc-100 text-zinc-700";
  return (
    <span
      data-testid="modo"
      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${clase}`}
    >
      {etiqueta}
    </span>
  );
}

function CitaCard({
  cita,
  idMensaje,
}: {
  cita: CitaAsistente;
  idMensaje: string;
}) {
  const nivelClase =
    NIVEL_CLASS[cita.nivel] ?? "border-zinc-200 bg-zinc-100 text-zinc-700";
  const esWeb = cita.origen === "web";
  const numeroFragmento = numeroDeFragmento(cita.fragmento_id);
  return (
    <li
      id={
        numeroFragmento !== null
          ? `cita-${idMensaje}-F${numeroFragmento}`
          : undefined
      }
      data-cita={
        numeroFragmento !== null ? `F${numeroFragmento}` : undefined
      }
      className="rounded-xl border border-zinc-200 bg-white p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${nivelClase}`}
        >
          {cita.nivel_etiqueta}
        </span>
        {esWeb ? (
          <span className="inline-flex rounded-full border border-orange-200 bg-orange-50 px-2.5 py-0.5 text-xs font-medium text-orange-800">
            Fuente web · no verificada
          </span>
        ) : null}
        {cita.es_prueba ? (
          <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800">
            Documento ficticio de prueba
          </span>
        ) : null}
      </div>
      <p className="mt-2 text-sm font-semibold text-zinc-950">{cita.titulo}</p>
      <p className="mt-0.5 text-xs text-zinc-500">
        {cita.numero ?? "Sin número"}
        {cita.referencia ? ` · ${cita.referencia}` : ""}
      </p>
      <blockquote className="mt-3 border-l-2 border-zinc-300 pl-3 text-sm leading-6 text-zinc-700">
        «{cita.cita_textual}»
      </blockquote>
      {cita.url_oficial ? (
        <a
          href={cita.url_oficial}
          target="_blank"
          rel="noreferrer"
          data-testid={esWeb ? "enlace-web" : "enlace-fuente"}
          className="mt-2 inline-block text-xs font-medium text-sky-700 underline-offset-2 hover:underline"
        >
          {esWeb ? "Fuente web · no verificada ↗" : "Ver fuente oficial ↗"}
        </a>
      ) : null}
    </li>
  );
}

function FragmentoResumen({ fragmento }: { fragmento: FragmentoUsado }) {
  const nivelClase =
    NIVEL_CLASS[fragmento.nivel] ??
    "border-zinc-200 bg-zinc-100 text-zinc-700";
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-600">
      <span className="flex flex-wrap items-center gap-2">
        <span
          className={`inline-flex rounded-full border px-2 py-0.5 font-medium ${nivelClase}`}
        >
          {fragmento.nivel_etiqueta}
        </span>
        <span className="font-medium text-zinc-800">
          {fragmento.numero ??
            fragmento.referencia ??
            `Fragmento ${fragmento.fragmento_id}`}
        </span>
      </span>
      <span className="tabular-nums">
        score {fragmento.score.toFixed(3)}
      </span>
    </li>
  );
}

function RespuestaCard({
  respuesta,
  idMensaje,
  onConfirmarConsulta,
  consultando = false,
  evaluable = false,
  empresaId = "",
}: {
  respuesta: RespuestaAsistente;
  idMensaje: string;
  onConfirmarConsulta?: (texto: string) => void;
  consultando?: boolean;
  evaluable?: boolean;
  empresaId?: string;
}) {
  const citasRef = useRef<HTMLDetailsElement | null>(null);
  const contenedorRef = useRef<HTMLElement | null>(null);
  const citas = Array.isArray(respuesta.citas) ? respuesta.citas : [];
  const fragmentos = Array.isArray(respuesta.fragmentos_usados)
    ? respuesta.fragmentos_usados
    : [];
  const normalizacion = respuesta.normalizacion;
  const mostrarEntendimiento =
    normalizacion?.mostrar_entendimiento === true &&
    (normalizacion.cambio === true ||
      (normalizacion.requiere_confirmacion === true &&
        Boolean(normalizacion.sugerencia)));
  const disponibles = citasDisponibles(citas);
  const segmentos = segmentosConMarcadores(
    respuesta.respuesta,
    disponibles,
  );
  const motivoModo =
    textoMotivoModo(respuesta.motivo_modo) ||
    "No se pudo validar una redacción; se muestran fragmentos literales de las fuentes.";

  function abrirCita(numero: number) {
    if (citasRef.current) citasRef.current.open = true;
    // El panel de fuentes puede estar plegado: se espera un cuadro para que
    // el navegador ya lo haya dibujado antes de desplazarse a la cita.
    const buscar = () => {
      const destino = contenedorRef.current?.querySelector(
        `[data-cita="F${numero}"]`,
      );
      destino?.scrollIntoView({ behavior: "smooth", block: "center" });
    };
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(buscar);
    });
  }

  return (
    <article
      ref={contenedorRef}
      data-testid="respuesta"
      className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex rounded-full bg-zinc-950 px-2.5 py-0.5 text-xs font-semibold text-white">
          Asistente
        </span>
        <BadgeModo modo={respuesta.modo} />
        {respuesta.conflicto ? (
          <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
            Conflicto de posturas
          </span>
        ) : null}
      </div>

      <div className="mt-3 whitespace-pre-wrap text-sm leading-6 text-zinc-800">
        {segmentos.map((segmento, indice) => {
          if (segmento.tipo === "texto") {
            return <span key={`texto-${indice}`}>{segmento.texto}</span>;
          }
          if (segmento.tipo === "enlace") {
            return (
              <a
                key={`enlace-${indice}`}
                href={segmento.url}
                target="_blank"
                rel="noreferrer"
                data-testid="enlace-respuesta"
                className="break-all font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900"
              >
                {segmento.texto}
              </a>
            );
          }
          return (
            <button
              key={`marcador-${segmento.numero}-${indice}`}
              type="button"
              data-testid={`marcador-${segmento.etiqueta}`}
              onClick={() => abrirCita(segmento.numero)}
              aria-label={`Ver cita ${segmento.etiqueta}`}
              className="mx-0.5 inline rounded border border-sky-200 bg-sky-50 px-1 py-0 align-baseline text-xs font-semibold text-sky-800 hover:bg-sky-100"
            >
              [{segmento.etiqueta}]
            </button>
          );
        })}
      </div>

      {mostrarEntendimiento && normalizacion ? (
        <div
          data-testid="entendimiento"
          className="mt-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900"
        >
          <p>
            <span className="font-semibold">
              Entendí tu consulta como:
            </span>{" "}
            «{normalizacion.texto_entendido}»
            {normalizacion.confianza === "baja" ? (
              <span className="ml-2 inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
                Confianza baja
              </span>
            ) : null}
          </p>
          {normalizacion.requiere_confirmacion ? (
            <div data-testid="confirmacion-normalizacion" className="mt-2">
              {normalizacion.sugerencia ? (
                <>
                  <p>¿Quisiste decir «{normalizacion.sugerencia}»?</p>
                  {onConfirmarConsulta ? (
                    <button
                      type="button"
                      data-testid="confirmar-sugerencia"
                      disabled={consultando}
                      onClick={() =>
                        onConfirmarConsulta(normalizacion.sugerencia ?? "")
                      }
                      className="mt-2 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-semibold text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      Sí, consultar así
                    </button>
                  ) : null}
                </>
              ) : (
                <p>
                  No se reconoció «
                  {(normalizacion.no_reconocidas ?? []).join(", ")}».
                  Reformula la consulta con otras palabras.
                </p>
              )}
            </div>
          ) : null}
        </div>
      ) : null}

      {respuesta.abstencion ? (
        <div
          role="status"
          data-testid="abstencion"
          className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          <p className="font-semibold">Abstención</p>
          <p className="mt-1">
            {textoMotivoAbstencion(respuesta.motivo_abstencion)}
          </p>
        </div>
      ) : null}

      {respuesta.modo === "extractivo" ? (
        <div
          role="status"
          data-testid="modo-extractivo"
          className="mt-4 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900"
        >
          <p className="font-semibold">Modo extractivo</p>
          <p className="mt-1">{motivoModo}</p>
        </div>
      ) : null}

      {respuesta.conflicto ? (
        <div
          role="status"
          data-testid="conflicto"
          className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          <p className="font-semibold">Hay posturas distintas en las fuentes</p>
          <p className="mt-1">
            Revisa las citas y su nivel antes de concluir. El asistente no
            resuelve el conflicto por sí mismo.
          </p>
        </div>
      ) : null}

      {citas.length > 0 ? (
        <details
          open
          ref={citasRef}
          data-testid="citas"
          className="mt-4 rounded-xl border border-zinc-200 bg-zinc-50"
        >
          <summary className="cursor-pointer list-none px-4 py-3 text-sm font-semibold text-zinc-950">
            Fuentes citadas ({citas.length})
          </summary>
          <ul className="space-y-2 border-t border-zinc-200 p-3">
            {citas.map((cita) => (
              <CitaCard
                key={`${cita.fragmento_id}-${cita.chunk_id}`}
                cita={cita}
                idMensaje={idMensaje}
              />
            ))}
          </ul>
        </details>
      ) : null}

      {fragmentos.length > citas.length ? (
        <details className="mt-3 rounded-xl border border-zinc-200 bg-zinc-50">
          <summary className="cursor-pointer list-none px-4 py-3 text-sm font-semibold text-zinc-950">
            Fragmentos recuperados ({fragmentos.length})
          </summary>
          <ul className="space-y-2 border-t border-zinc-200 p-3">
            {fragmentos.map((fragmento) => (
              <FragmentoResumen
                key={`${fragmento.fragmento_id}-${fragmento.chunk_id}`}
                fragmento={fragmento}
              />
            ))}
          </ul>
        </details>
      ) : null}

      {evaluable ? (
        <AccionesEvaluacion
          empresaId={empresaId}
          consultaId={respuesta.consulta_ia_id}
        />
      ) : null}
    </article>
  );
}

function FuentesPanel({
  fuentes,
  cargando,
  error,
}: {
  fuentes: FuenteCorpus[];
  cargando: boolean;
  error: string | null;
}) {
  const resumen = cargando
    ? "Cargando..."
    : error
      ? "No disponible"
      : `${fuentes.length} fuente${fuentes.length === 1 ? "" : "s"}`;

  return (
    <details
      data-testid="fuentes-panel"
      className="mt-6 rounded-2xl border border-zinc-200 bg-white shadow-sm"
    >
      <summary className="flex cursor-pointer list-none flex-col gap-1 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <span>
          <span className="block text-lg font-semibold text-zinc-950">
            Fuentes del corpus
          </span>
          <span className="block text-sm text-zinc-600">
            Normas, informes y RTF disponibles para citar. Pulsa para abrir o
            cerrar.
          </span>
        </span>
        <span className="text-sm font-medium text-zinc-500">{resumen}</span>
      </summary>
      <div className="border-t border-zinc-200 p-5">
        {error ? (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        ) : cargando ? (
          <p className="text-sm text-zinc-600">Cargando fuentes...</p>
        ) : fuentes.length === 0 ? (
          <p className="text-sm text-zinc-600">
            No hay fuentes cargadas en el corpus.
          </p>
        ) : (
          <ul className="grid gap-2 sm:grid-cols-2">
            {fuentes.map((fuente) => {
              const nivelClase =
                NIVEL_CLASS[fuente.nivel] ??
                "border-zinc-200 bg-zinc-100 text-zinc-700";
              return (
                <li
                  key={fuente.id}
                  className="rounded-xl border border-zinc-200 bg-zinc-50 p-4"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${nivelClase}`}
                    >
                      {fuente.nivel_etiqueta}
                    </span>
                    {fuente.es_prueba ? (
                      <span className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800">
                        Ficticio de prueba
                      </span>
                    ) : null}
                    {fuente.nivel === 5 ? (
                      <span className="inline-flex rounded-full border border-zinc-300 bg-white px-2.5 py-0.5 text-xs font-medium text-zinc-600">
                        No citable
                      </span>
                    ) : null}
                  </div>
                  <p className="mt-2 text-sm font-semibold text-zinc-950">
                    {fuente.titulo}
                  </p>
                  <p className="mt-0.5 text-xs text-zinc-500">
                    {fuente.numero ?? "Sin número"} ·{" "}
                    {fuente.cantidad_fragmentos} fragmento
                    {fuente.cantidad_fragmentos === 1 ? "" : "s"}
                  </p>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </details>
  );
}

function AsistentePanel() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const router = useRouter();

  const [empresa, setEmpresa] = useState<Empresa | null>(null);
  const [cargandoEmpresa, setCargandoEmpresa] = useState(true);
  const [prohibido, setProhibido] = useState(false);
  const [errorEmpresa, setErrorEmpresa] = useState<string | null>(null);

  const [mensajes, setMensajes] = useState<Mensaje[]>([]);
  const [pregunta, setPregunta] = useState("");
  const [archivos, setArchivos] = useState<ArchivoAdjunto[]>([]);
  const [subiendoArchivo, setSubiendoArchivo] = useState(false);
  const [errorArchivo, setErrorArchivo] = useState<string | null>(null);
  const archivoInputRef = useRef<HTMLInputElement | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [calentando, setCalentando] = useState(true);
  const [estadoEspera, setEstadoEspera] = useState<string | null>(null);
  const [historialAbierto, setHistorialAbierto] = useState(false);

  const [conversaciones, setConversaciones] = useState<Conversacion[]>([]);
  const [totalConversaciones, setTotalConversaciones] = useState(0);
  const [conversacionesCargando, setConversacionesCargando] = useState(true);
  const [cargandoMasConversaciones, setCargandoMasConversaciones] =
    useState(false);
  const [conversacionesError, setConversacionesError] = useState<
    string | null
  >(null);
  const [conversacionActivaId, setConversacionActivaId] = useState<
    string | null
  >(null);
  const [cargandoMensajes, setCargandoMensajes] = useState(false);
  const [cargandoMasMensajes, setCargandoMasMensajes] = useState(false);
  const [mensajesError, setMensajesError] = useState<string | null>(null);
  const [totalMensajes, setTotalMensajes] = useState(0);
  const [mensajesCargados, setMensajesCargados] = useState(0);
  const [mensajesNuevosSesion, setMensajesNuevosSesion] = useState(0);

  const [fuentes, setFuentes] = useState<FuenteCorpus[]>([]);
  const [fuentesCargando, setFuentesCargando] = useState(true);
  const [fuentesError, setFuentesError] = useState<string | null>(null);

  const finHistorialRef = useRef<HTMLDivElement | null>(null);
  const solicitudRef = useRef<AbortController | null>(null);
  const mensajesSolicitudRef = useRef<AbortController | null>(null);
  const secuenciaRef = useRef(0);

  const puedeUsar =
    empresa !== null && puedeUsarAsistente(empresa.roles);
  const puedeEvaluar = empresa !== null && esEspecialista(empresa.roles);
  const puedeAdjuntar =
    empresa !== null &&
    empresa.roles.some((rol) => rol === "cliente" || rol === "especialista");
  const puedeVerFuentes =
    empresa !== null &&
    empresa.roles.some((rol) =>
      (ROLES_FUENTES as readonly string[]).includes(rol),
    );

  function nuevoId(): string {
    secuenciaRef.current += 1;
    return `mensaje-${secuenciaRef.current}`;
  }

  useEffect(() => {
    // Calienta al abrir el asistente para cualquier rol con acceso al chat,
    // incluido el cliente. Las fuentes del corpus siguen ocultas para él.
    if (empresa === null || !puedeUsar) return;
    const token = getToken();
    if (!token) return;
    void apiFetch("/asistente/calentar", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }).catch(() => {
      // Calentamiento best-effort: no bloquea la pantalla.
    });
  }, [empresa, puedeUsar]);

  useEffect(() => {
    let guardado: string | null = null;
    try {
      guardado = window.localStorage.getItem(HISTORIAL_STORAGE_KEY);
    } catch {
      guardado = null;
    }
    if (guardado === "1") {
      setHistorialAbierto(true);
      return;
    }
    if (guardado === "0") {
      setHistorialAbierto(false);
      return;
    }
    // Sin preferencia guardada: abierto en escritorio, cerrado en pantallas chicas.
    setHistorialAbierto(window.matchMedia("(min-width: 1024px)").matches);
  }, []);

  function guardarPreferenciaHistorial(abierto: boolean) {
    try {
      window.localStorage.setItem(HISTORIAL_STORAGE_KEY, abierto ? "1" : "0");
    } catch {
      // Sin almacenamiento local: el estado sigue valiendo en esta sesión.
    }
  }

  function alternarHistorial() {
    setHistorialAbierto((prev) => {
      const siguiente = !prev;
      guardarPreferenciaHistorial(siguiente);
      return siguiente;
    });
  }

  function cerrarHistorial() {
    guardarPreferenciaHistorial(false);
    setHistorialAbierto(false);
  }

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

    async function cargarEmpresa() {
      try {
        const data = await pedir<Empresa>(
          `/empresas/${empresaId}`,
          authToken,
        );
        if (cancelado) return;
        setEmpresa(data);
        setCalentando(true);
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
          setProhibido(true);
          return;
        }
        setErrorEmpresa(
          "No se pudo cargar la empresa. Revisa la conexión con la API.",
        );
      } finally {
        if (!cancelado) setCargandoEmpresa(false);
      }
    }

    void cargarEmpresa();
    return () => {
      cancelado = true;
    };
  }, [empresaId, router]);

  useEffect(() => {
    if (!puedeVerFuentes) return;

    const controller = new AbortController();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return () => controller.abort();
    }
    const authToken = token;

    async function cargarFuentes() {
      setFuentesCargando(true);
      setFuentesError(null);
      try {
        const data = await pedir<FuenteCorpus[]>(
          "/corpus/fuentes",
          authToken,
          controller.signal,
        );
        if (!controller.signal.aborted) setFuentes(data);
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (err instanceof ApiError && err.status === 403) {
          setFuentesError(
            "No tienes permiso para ver las fuentes del corpus.",
          );
          return;
        }
        setFuentesError("No se pudieron cargar las fuentes del corpus.");
      } finally {
        if (!controller.signal.aborted) setFuentesCargando(false);
      }
    }

    void cargarFuentes();
    return () => controller.abort();
  }, [puedeVerFuentes, router]);

  useEffect(() => {
    if (!puedeUsar) return;

    const controller = new AbortController();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return () => controller.abort();
    }
    const authToken = token;

    async function cargarConversaciones() {
      setConversacionActivaId(null);
      setMensajes([]);
      setMensajesError(null);
      setTotalMensajes(0);
      setMensajesCargados(0);
      setMensajesNuevosSesion(0);
      setConversacionesCargando(true);
      setConversacionesError(null);
      try {
        const data = await pedir<PaginaConversaciones>(
          `/empresas/${empresaId}/conversaciones?limit=${LIMITE_CONVERSACIONES}&offset=0`,
          authToken,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setConversaciones(data.items);
        setTotalConversaciones(data.total);
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (err instanceof ApiError && err.status === 403) {
          setConversacionesError(
            "No tienes permiso para ver las conversaciones de esta empresa.",
          );
          return;
        }
        setConversacionesError(
          "No se pudieron cargar tus conversaciones guardadas.",
        );
      } finally {
        if (!controller.signal.aborted) setConversacionesCargando(false);
      }
    }

    void cargarConversaciones();
    return () => controller.abort();
  }, [empresaId, puedeUsar, router]);

  useEffect(() => {
    return () => {
      solicitudRef.current?.abort();
      mensajesSolicitudRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (mensajes.length === 0 && !enviando) return;
    finHistorialRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "end",
    });
  }, [enviando, mensajes]);

  function refrescarConversaciones() {
    const token = getToken();
    if (!token) return;
    void pedir<PaginaConversaciones>(
      `/empresas/${empresaId}/conversaciones?limit=${LIMITE_CONVERSACIONES}&offset=0`,
      token,
    )
      .then((data) => {
        setConversaciones(data.items);
        setTotalConversaciones(data.total);
        setConversacionesError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        setConversacionesError(
          "No se pudo actualizar la lista de conversaciones.",
        );
      });
  }

  async function cargarArchivosDe(conversacionId: string) {
    const token = getToken();
    if (!token) return;
    try {
      const datos = await pedir<ArchivoAdjunto[]>(
        `/empresas/${empresaId}/archivos?conversacion_id=${conversacionId}`,
        token,
      );
      setArchivos(datos);
    } catch {
      setArchivos([]);
    }
  }

  async function adjuntarArchivo(archivo: File) {
    setErrorArchivo(null);
    if (archivo.size > LIMITE_ARCHIVO_BYTES) {
      setErrorArchivo("El archivo supera el límite de 100 MB.");
      return;
    }
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setSubiendoArchivo(true);
    try {
      const cuerpo = new FormData();
      cuerpo.set("archivo", archivo);
      if (conversacionActivaId) {
        cuerpo.set("conversacion_id", conversacionActivaId);
      }
      const response = await apiFetch(`/empresas/${empresaId}/archivos`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: cuerpo,
      });
      if (!response.ok) {
        throw new ApiError(
          response.status,
          (await leerDetalleError(response)) ?? "No se pudo subir el archivo.",
        );
      }
      const dato = (await response.json()) as ArchivoAdjunto;
      if (dato.id) {
        if (dato.conversacion_id && dato.conversacion_id !== conversacionActivaId) {
          setConversacionActivaId(dato.conversacion_id);
        }
        setArchivos((prev) => [...prev.filter((item) => item.id !== dato.id), dato]);
        let estadoActual = dato.estado;
        for (
          let intento = 0;
          intento < 30 && !ESTADOS_ARCHIVO_FINAL.includes(estadoActual);
          intento += 1
        ) {
          await new Promise((resolve) => setTimeout(resolve, 800));
          const estado = await pedir<ArchivoAdjunto>(`/archivos/${dato.id}`, token);
          estadoActual = estado.estado;
          setArchivos((prev) =>
            prev.map((item) => (item.id === estado.id ? estado : item)),
          );
        }
      }
    } catch (err) {
      setErrorArchivo(
        err instanceof ApiError
          ? err.message
          : "No se pudo adjuntar el archivo. Inténtalo de nuevo.",
      );
    } finally {
      setSubiendoArchivo(false);
      if (archivoInputRef.current) archivoInputRef.current.value = "";
    }
  }

  async function abrirConversacion(conversacion: Conversacion) {
    if (enviando || cargandoMensajes) return;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    mensajesSolicitudRef.current?.abort();
    const controller = new AbortController();
    mensajesSolicitudRef.current = controller;
    setConversacionActivaId(conversacion.id);
    setMensajes([]);
    setMensajesError(null);
    setTotalMensajes(0);
    setMensajesCargados(0);
    setMensajesNuevosSesion(0);
    setCargandoMensajes(true);
    try {
      const data = await pedir<PaginaMensajes>(
        `/conversaciones/${conversacion.id}/mensajes?limit=${LIMITE_MENSAJES}&offset=0`,
        token,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setMensajes(mapearMensajesGuardados(data.items));
      setMensajesCargados(data.items.length);
      setTotalMensajes(data.total);
      void cargarArchivosDe(conversacion.id);
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (err instanceof ApiError && err.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      if (err instanceof ApiError && err.status === 404) {
        setMensajesError("La conversación ya no está disponible.");
        setConversacionActivaId(null);
        refrescarConversaciones();
        return;
      }
      setMensajesError("No se pudieron cargar los mensajes.");
    } finally {
      if (!controller.signal.aborted) setCargandoMensajes(false);
      if (mensajesSolicitudRef.current === controller) {
        mensajesSolicitudRef.current = null;
      }
    }
  }

  async function cargarMasMensajes() {
    if (!conversacionActivaId || cargandoMasMensajes || enviando) return;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setCargandoMasMensajes(true);
    try {
      const data = await pedir<PaginaMensajes>(
        `/conversaciones/${conversacionActivaId}/mensajes?limit=${LIMITE_MENSAJES}&offset=${mensajesCargados}`,
        token,
      );
      const nuevos = mapearMensajesGuardados(data.items);
      setMensajes((prev) => {
        const existentes = new Set(prev.map((mensaje) => mensaje.id));
        return [
          ...prev,
          ...nuevos.filter((mensaje) => !existentes.has(mensaje.id)),
        ];
      });
      setMensajesCargados((prev) => prev + data.items.length);
      setTotalMensajes(data.total);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      setMensajesError("No se pudieron cargar más mensajes.");
    } finally {
      setCargandoMasMensajes(false);
    }
  }

  async function renombrarConversacion(
    id: string,
    titulo: string,
  ): Promise<string | null> {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return "La sesión expiró. Vuelve a iniciar sesión.";
    }
    try {
      const actualizada = await pedir<Conversacion>(
        `/conversaciones/${id}`,
        token,
        undefined,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ titulo }),
        },
      );
      setConversaciones((prev) =>
        prev.map((item) => (item.id === id ? actualizada : item)),
      );
      return null;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearToken();
        router.replace("/login");
        return "La sesión expiró. Vuelve a iniciar sesión.";
      }
      return err instanceof ApiError
        ? err.message
        : "No se pudo renombrar la conversación.";
    }
  }

  async function eliminarConversacion(id: string): Promise<string | null> {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return "La sesión expiró. Vuelve a iniciar sesión.";
    }
    try {
      await pedir<{ id: string; eliminada_en: string }>(
        `/conversaciones/${id}`,
        token,
        undefined,
        { method: "DELETE" },
      );
      setConversaciones((prev) => prev.filter((item) => item.id !== id));
      setTotalConversaciones((prev) => Math.max(0, prev - 1));
      if (conversacionActivaId === id) {
        mensajesSolicitudRef.current?.abort();
        setConversacionActivaId(null);
        setMensajes([]);
        setMensajesError(null);
        setTotalMensajes(0);
        setMensajesCargados(0);
        setMensajesNuevosSesion(0);
        setCargandoMensajes(false);
      }
      return null;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearToken();
        router.replace("/login");
        return "La sesión expiró. Vuelve a iniciar sesión.";
      }
      return err instanceof ApiError
        ? err.message
        : "No se pudo eliminar la conversación.";
    }
  }

  function nuevaConversacion() {
    if (enviando || cargandoMensajes) return;
    mensajesSolicitudRef.current?.abort();
    setConversacionActivaId(null);
    setArchivos([]);
    setErrorArchivo(null);
    setMensajes([]);
    setMensajesError(null);
    setTotalMensajes(0);
    setMensajesCargados(0);
    setMensajesNuevosSesion(0);
    setCargandoMensajes(false);
  }

  async function cargarMasConversaciones() {
    if (cargandoMasConversaciones || enviando) return;
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setCargandoMasConversaciones(true);
    try {
      const data = await pedir<PaginaConversaciones>(
        `/empresas/${empresaId}/conversaciones?limit=${LIMITE_CONVERSACIONES}&offset=${conversaciones.length}`,
        token,
      );
      setConversaciones((prev) => {
        const existentes = new Set(prev.map((item) => item.id));
        return [
          ...prev,
          ...data.items.filter((item) => !existentes.has(item.id)),
        ];
      });
      setTotalConversaciones(data.total);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearToken();
        router.replace("/login");
        return;
      }
      setConversacionesError(
        "No se pudieron cargar más conversaciones.",
      );
    } finally {
      setCargandoMasConversaciones(false);
    }
  }

  async function consultar(texto: string) {
    const limpio = texto.trim();
    if (
      !limpio ||
      enviando ||
      cargandoMensajes ||
      !puedeUsar ||
      solicitudRef.current
    )
      return;

    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    const idUsuario = nuevoId();
    setMensajes((prev) => [
      ...prev,
      { id: idUsuario, rol: "usuario", texto: limpio },
    ]);
    setPregunta("");
    setEnviando(true);
    setEstadoEspera("Consultando fuentes...");

    const controller = new AbortController();
    solicitudRef.current = controller;

    try {
      for (let intento = 0; intento <= REINTENTOS_MAX; intento += 1) {
        if (intento > 0) {
          setEstadoEspera("El modelo está arrancando, reintentando...");
          await esperar(ESPERA_REINTENTO_MS, controller.signal);
          if (controller.signal.aborted) return;
        }

        let response: Response;
        try {
          const cuerpo: Record<string, unknown> = { pregunta: limpio };
          if (conversacionActivaId) {
            cuerpo.conversacion_id = conversacionActivaId;
          }
          const archivosListos = archivos
            .filter((item) => item.estado === "listo")
            .map((item) => item.id);
          if (archivosListos.length > 0) {
            cuerpo.archivo_ids = archivosListos;
          }
          response = await apiFetch(`/empresas/${empresaId}/chat`, {
            method: "POST",
            headers: {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json",
            },
            body: JSON.stringify(cuerpo),
            signal: controller.signal,
          });
        } catch (err) {
          if (controller.signal.aborted) return;
          if (esErrorCalentando(err) && intento < REINTENTOS_MAX) {
            continue;
          }
          throw err;
        }

        if (controller.signal.aborted) return;

        if (!response.ok) {
          if (response.status === 401) {
            clearToken();
            router.replace("/login");
            return;
          }
          if (response.status === 403) {
            setProhibido(true);
            return;
          }
          const detalle = await leerDetalleError(response);
          const error = new ApiError(
            response.status,
            detalle ?? "No se pudo consultar el asistente.",
          );
          if (esErrorCalentando(error) && intento < REINTENTOS_MAX) {
            continue;
          }
          throw error;
        }

        const data = (await response.json()) as RespuestaAsistente;
        if (controller.signal.aborted) return;
        setCalentando(false);
        const idStored = data.consulta_ia_id ?? null;
        const idAsistente = idStored
          ? `guardado-${idStored}-respuesta`
          : nuevoId();
        const idUsuarioFinal = idStored
          ? `guardado-${idStored}-pregunta`
          : idUsuario;
        setMensajes((prev) => [
          ...prev.map((mensaje) =>
            mensaje.id === idUsuario
              ? { ...mensaje, id: idUsuarioFinal }
              : mensaje,
          ),
          { id: idAsistente, rol: "asistente", respuesta: data },
        ]);
        if (data.conversacion_id) {
          if (conversacionActivaId !== data.conversacion_id) {
            setConversacionActivaId(data.conversacion_id);
            setMensajesCargados(0);
            setMensajesNuevosSesion(1);
            setTotalMensajes(1);
          } else {
            setMensajesNuevosSesion((prev) => prev + 1);
            setTotalMensajes((prev) => prev + 1);
          }
        }
        refrescarConversaciones();
        return;
      }
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === "AbortError")
      ) {
        return;
      }
      const textoError = mensajeErrorConsulta(err);
      const idError = nuevoId();
      setMensajes((prev) => [
        ...prev,
        {
          id: idError,
          rol: "error",
          texto: textoError,
          reintentar: limpio,
        },
      ]);
    } finally {
      setEstadoEspera(null);
      if (!controller.signal.aborted) setEnviando(false);
      if (solicitudRef.current === controller) solicitudRef.current = null;
    }
  }

  function enviar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void consultar(pregunta);
  }

  if (cargandoEmpresa) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
        <p className="text-zinc-600">Cargando el asistente...</p>
      </main>
    );
  }

  if (prohibido) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-3xl bg-zinc-50 px-4 py-8 sm:px-6">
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
          <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Asistente tributario
          </h1>
        </header>
        <section
          role="alert"
          data-testid="acceso-denegado"
          className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6"
        >
          <h2 className="font-semibold text-amber-900">
            No tienes acceso al asistente
          </h2>
          <p className="mt-2 text-sm text-amber-900">
            No tienes acceso a esta empresa o tu rol no permite usar el
            asistente. El asistente está disponible para clientes,
            administradores, especialistas y revisores de la empresa.
          </p>
        </section>
      </main>
    );
  }

  if (errorEmpresa || !empresa) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-3xl bg-zinc-50 px-4 py-8 sm:px-6">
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
          <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Asistente tributario
          </h1>
        </header>
        <section
          role="alert"
          className="mt-6 rounded-2xl border border-red-200 bg-red-50 p-6"
        >
          <h2 className="font-semibold text-red-900">
            No se pudo abrir el asistente
          </h2>
          <p className="mt-2 text-sm text-red-900">
            {errorEmpresa ??
              "No tienes acceso a esta empresa o no existe."}
          </p>
        </section>
      </main>
    );
  }

  if (!puedeUsar) {
    return (
      <main className="mx-auto min-h-screen w-full max-w-3xl bg-zinc-50 px-4 py-8 sm:px-6">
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
            Asistente tributario
          </h1>
        </header>
        <section
          role="alert"
          data-testid="acceso-denegado"
          className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6"
        >
          <h2 className="font-semibold text-amber-900">
            No tienes permiso para usar el asistente
          </h2>
          <p className="mt-2 text-sm text-amber-900">
            El asistente está disponible para clientes, administradores,
            especialistas y revisores de la empresa. Si necesitas una consulta
            tributaria, contacta a tu asesor.
          </p>
        </section>
      </main>
    );
  }

  return (
    <div className="min-h-screen w-full bg-zinc-50 text-zinc-950">
      <main className={`${CONTENEDOR_ASISTENTE} min-h-screen pb-48 pt-8`}>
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
          <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <BrandText className="text-xs uppercase tracking-[0.18em] text-zinc-500" />
              <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
                Asistente tributario · {empresa.razon_social}
              </h1>
              <p className="mt-1 text-sm text-zinc-600">
                RUC {empresa.ruc} · consultas con citas verificables. El
                asistente solo lee fuentes; no presenta declaraciones ni envía
                nada al cliente.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex w-fit rounded-full border border-zinc-200 bg-white px-3 py-1 text-xs font-medium text-zinc-600">
                Historial guardado
              </span>
              <button
                type="button"
                data-testid="toggle-historial"
                aria-expanded={historialAbierto}
                aria-controls="panel-conversaciones"
                onClick={alternarHistorial}
                className="inline-flex w-fit items-center gap-1.5 rounded-full border border-zinc-300 bg-white px-3 py-1 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  className="h-4 w-4"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                >
                  <path d="M4 6h16M4 12h16M4 18h16" />
                </svg>
                {historialAbierto ? "Ocultar historial" : "Mostrar historial"}
              </button>
            </div>
          </div>
        </header>

        {calentando && puedeUsar ? (
          <div
            role="status"
            data-testid="calentando"
            className="mt-4 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900"
          >
            Calentando el modelo, la primera vez puede tardar unos 3 minutos.
          </div>
        ) : null}

        <div className="mt-6 flex flex-col gap-6 lg:flex-row lg:items-start">
          {historialAbierto ? (
            <>
              <div
                aria-hidden="true"
                onClick={cerrarHistorial}
                className="fixed inset-0 z-30 bg-zinc-950/30 lg:hidden"
              />
              <ConversacionesPanel
                conversaciones={conversaciones}
                total={totalConversaciones}
                activaId={conversacionActivaId}
                cargando={conversacionesCargando}
                cargandoMas={cargandoMasConversaciones}
                error={conversacionesError}
                deshabilitado={enviando || cargandoMensajes}
                onNueva={nuevaConversacion}
                onAbrir={(conversacion) => void abrirConversacion(conversacion)}
                onRenombrar={renombrarConversacion}
                onEliminar={eliminarConversacion}
                onCargarMas={() => void cargarMasConversaciones()}
                onCerrar={cerrarHistorial}
              />
            </>
          ) : null}

          <div className="min-w-0 flex-1">
            {puedeVerFuentes ? (
              <FuentesPanel
                fuentes={fuentes}
                cargando={fuentesCargando}
                error={fuentesError}
              />
            ) : null}

            <section
              data-testid="historial"
              aria-live="polite"
              aria-label="Historial de la consulta"
              className="mt-6 space-y-4"
            >
              {cargandoMensajes ? (
                <div className="rounded-2xl border border-zinc-200 bg-white px-4 py-3 text-sm text-zinc-600 shadow-sm">
                  Cargando mensajes...
                </div>
              ) : null}

              {mensajesError ? (
                <div
                  role="alert"
                  className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
                >
                  {mensajesError}
                </div>
              ) : null}

              {!cargandoMensajes &&
              mensajes.length === 0 &&
              !enviando &&
              !mensajesError ? (
                <div className="rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
                  <h2 className="text-lg font-semibold text-zinc-950">
                    Consulta normativa con fuentes verificables
                  </h2>
                  <p className="mt-2 text-sm text-zinc-600">
                    Pregunta por normativa, informes o RTF. El asistente
                    responde solo con fuentes citables o se abstiene si no hay
                    evidencia suficiente.
                  </p>
                  <p className="mt-4 text-sm font-medium text-zinc-800">
                    Prueba con una de estas preguntas:
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {PREGUNTAS_SUGERIDAS.map((sugerida) => (
                      <button
                        key={sugerida}
                        type="button"
                        disabled={enviando}
                        onClick={() => void consultar(sugerida)}
                        className="rounded-full border border-zinc-300 bg-white px-3 py-1.5 text-left text-sm text-zinc-800 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {sugerida}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {mensajes.map((mensaje) => {
                if (mensaje.rol === "usuario") {
                  return (
                    <div key={mensaje.id} className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-zinc-950 px-4 py-3 text-sm text-white shadow-sm">
                        <p className="whitespace-pre-wrap">{mensaje.texto}</p>
                      </div>
                    </div>
                  );
                }
                if (mensaje.rol === "asistente") {
                  return (
                    <RespuestaCard
                      key={mensaje.id}
                      respuesta={mensaje.respuesta}
                      idMensaje={mensaje.id}
                      onConfirmarConsulta={(texto) => void consultar(texto)}
                      consultando={enviando}
                      evaluable={puedeEvaluar}
                      empresaId={empresaId}
                    />
                  );
                }
                return (
                  <div
                    key={mensaje.id}
                    role="alert"
                    className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
                  >
                    <p className="font-semibold">
                      No se pudo completar la consulta
                    </p>
                    <p className="mt-1">{mensaje.texto}</p>
                    {mensaje.reintentar ? (
                      <button
                        type="button"
                        data-testid="reintentar-consulta"
                        onClick={() => void consultar(mensaje.reintentar ?? "")}
                        disabled={enviando}
                        className="mt-3 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        Reintentar
                      </button>
                    ) : null}
                  </div>
                );
              })}

              {!cargandoMensajes &&
              conversacionActivaId &&
              mensajesCargados + mensajesNuevosSesion < totalMensajes ? (
                <button
                  type="button"
                  data-testid="cargar-mas-mensajes"
                  onClick={() => void cargarMasMensajes()}
                  disabled={cargandoMasMensajes || enviando}
                  className="w-full rounded-xl border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-700 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {cargandoMasMensajes
                    ? "Cargando mensajes..."
                    : "Cargar más mensajes"}
                </button>
              ) : null}

              {enviando ? (
                <div
                  data-testid="consultando"
                  className="flex items-center gap-2 rounded-2xl border border-zinc-200 bg-white px-4 py-3 text-sm text-zinc-600 shadow-sm"
                >
                  <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-zinc-500" />
                  {estadoEspera ?? "Consultando fuentes..."}
                </div>
              ) : null}

              <div ref={finHistorialRef} />
            </section>
          </div>
        </div>

        <footer className="fixed inset-x-0 bottom-0 z-20 border-t border-zinc-200 bg-zinc-50/95 backdrop-blur">
          <form
            onSubmit={enviar}
            className={`${CONTENEDOR_ASISTENTE} py-3`}
          >
            <div className="flex items-end gap-2">
              <label htmlFor="pregunta" className="sr-only">
                Pregunta para el asistente
              </label>
              <textarea
                id="pregunta"
                data-testid="pregunta"
                value={pregunta}
                onChange={(event) => setPregunta(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    void consultar(pregunta);
                  }
                }}
                rows={2}
                maxLength={1000}
                placeholder="Escribe tu consulta tributaria..."
                className="max-h-32 min-h-12 flex-1 resize-none rounded-xl border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
              />
              <button
                type="submit"
                data-testid="enviar"
                disabled={
                  enviando || cargandoMensajes || !pregunta.trim()
                }
                className="h-12 rounded-xl bg-zinc-950 px-5 text-sm font-semibold text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {enviando ? "Consultando..." : "Consultar"}
              </button>
            </div>
            {puedeAdjuntar ? (
              <div className="mt-2 flex flex-wrap items-center gap-2" data-testid="adjuntos">
                <input
                  ref={archivoInputRef}
                  type="file"
                  accept=".pdf,.docx,.xlsx,.txt,.csv"
                  className="hidden"
                  data-testid="archivo-input"
                  onChange={(event) => {
                    const seleccionado = event.target.files?.[0];
                    if (seleccionado) void adjuntarArchivo(seleccionado);
                  }}
                />
                <button
                  type="button"
                  data-testid="adjuntar-archivo"
                  disabled={subiendoArchivo || enviando}
                  onClick={() => archivoInputRef.current?.click()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {subiendoArchivo ? "Subiendo…" : "Adjuntar archivo"}
                </button>
                <span className="text-xs text-zinc-500">
                  PDF, DOCX, XLSX, TXT o CSV · máximo 100 MB · solo en esta conversación
                </span>
                {archivos.map((archivo) => (
                  <span
                    key={archivo.id}
                    data-testid="archivo-adjunto"
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs ${
                      archivo.estado === "bloqueado" || archivo.estado === "error"
                        ? "border-red-200 bg-red-50 text-red-700"
                        : archivo.estado === "listo"
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-sky-200 bg-sky-50 text-sky-800"
                    }`}
                  >
                    <span className="max-w-40 truncate">
                      {archivo.nombre_original ?? `documento${archivo.extension}`}
                    </span>
                    <span className="font-semibold">
                      {etiquetaEstadoArchivo(archivo.estado)}
                    </span>
                    {textoMotivoArchivo(archivo.motivo) ? (
                      <span
                        data-testid="archivo-motivo"
                        className="font-normal"
                      >
                        {textoMotivoArchivo(archivo.motivo)}
                      </span>
                    ) : null}
                  </span>
                ))}
              </div>
            ) : null}
            {errorArchivo ? (
              <p role="alert" data-testid="error-archivo" className="mt-2 text-xs text-red-600">
                {errorArchivo}
              </p>
            ) : null}
            <p id="aviso-asistente" className="mt-2 text-xs leading-5 text-zinc-500">
              El asistente solo lee fuentes. Toda respuesta es un borrador que
              requiere revisión humana; no presenta declaraciones, no paga y no
              envía nada al cliente. Tus conversaciones se guardan en tu
              historial privado y puedes eliminarlas desde el panel lateral.
            </p>
          </form>
        </footer>
      </main>
    </div>
  );
}

export default function AsistentePage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto min-h-screen w-full max-w-5xl bg-zinc-50 px-4 py-8 sm:px-6">
          <p className="text-zinc-600">Cargando el asistente...</p>
        </main>
      }
    >
      <AsistentePanel />
    </Suspense>
  );
}
