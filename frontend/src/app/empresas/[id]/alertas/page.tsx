"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { BrandText } from "@/components/BrandText";
import { LogoutButton } from "@/components/LogoutButton";
import { API_URL } from "@/lib/api";
import {
  ESTADO_CLASS,
  ESTADO_LABEL,
  ESTADOS,
  SEVERIDAD_CLASS,
  SEVERIDAD_LABEL,
  SEVERIDADES,
  type Alerta,
  type AlertaListResponse,
  type AlertaResumen,
  type Cruce,
  type EstadoAlerta,
  type ReglaOmitida,
  type Severidad,
  type Transicion,
  etiquetaPeriodo,
  fechaHora,
  transicionesDisponibles,
} from "@/lib/alertas";
import { clearToken, getToken } from "@/lib/auth";

type EmpresaAcceso = {
  id: string;
  ruc: string;
  razon_social: string;
  roles: string[];
};

type CruceEncolado = {
  empresa_id: string;
  anio_mes: string;
  job_id: string;
  estado: "encolado" | "ya_encolado";
};

type CruceFase = "idle" | "encolando" | "esperando" | "listo" | "timeout" | "error";

class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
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
    // Respuesta sin JSON: se usa el mensaje generico.
  }
  return null;
}

async function pedir<T>(
  ruta: string,
  token: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(`${API_URL}${ruta}`, {
    headers: { Authorization: `Bearer ${token}` },
    signal,
  });
  if (!response.ok) {
    throw new ApiError(
      response.status,
      (await leerDetalleError(response)) ?? "La API devolvió un error.",
    );
  }
  return (await response.json()) as T;
}

function dormir(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function mesActual(): string {
  const now = new Date();
  return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function esObjeto(valor: unknown): valor is Record<string, unknown> {
  return typeof valor === "object" && valor !== null && !Array.isArray(valor);
}

function etiquetaCampo(campo: string): string {
  const texto = campo.replaceAll("_", " ");
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

function numeroResumen(cruce: Cruce | null, clave: string): number | null {
  const valor = cruce?.resumen[clave];
  return typeof valor === "number" && Number.isFinite(valor) ? valor : null;
}

function reglasOmitidasDelCruce(cruce: Cruce | null): ReglaOmitida[] {
  const valor = cruce?.resumen.reglas_omitidas;
  if (!Array.isArray(valor)) return [];
  return valor.filter((item): item is ReglaOmitida => {
    return (
      item !== null &&
      typeof item === "object" &&
      "codigo" in item &&
      typeof (item as { codigo?: unknown }).codigo === "string"
    );
  });
}

function ValorDetalle({ valor }: { valor: unknown }) {
  if (valor === null || valor === undefined || valor === "") {
    return <span className="text-zinc-400">—</span>;
  }
  if (typeof valor === "boolean") {
    return <span>{valor ? "Sí" : "No"}</span>;
  }
  if (Array.isArray(valor)) {
    if (valor.length === 0) return <span className="text-zinc-400">—</span>;
    return (
      <ul className="list-disc space-y-0.5 pl-4">
        {valor.map((item, indice) => (
          <li key={`${indice}-${String(item).slice(0, 24)}`}>
            <ValorDetalle valor={item} />
          </li>
        ))}
      </ul>
    );
  }
  if (esObjeto(valor)) {
    const entradas = Object.entries(valor);
    if (entradas.length === 0) return <span className="text-zinc-400">—</span>;
    return (
      <dl className="space-y-1.5">
        {entradas.map(([campo, contenido]) => (
          <div
            key={campo}
            className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] gap-2"
          >
            <dt className="text-zinc-500">{etiquetaCampo(campo)}</dt>
            <dd className="break-words text-zinc-800">
              <ValorDetalle valor={contenido} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return <span className="break-words">{String(valor)}</span>;
}

function BadgeSeveridad({ severidad }: { severidad: Severidad }) {
  return (
    <span
      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${SEVERIDAD_CLASS[severidad]}`}
    >
      {SEVERIDAD_LABEL[severidad]}
    </span>
  );
}

function BadgeEstado({ estado }: { estado: EstadoAlerta }) {
  return (
    <span
      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-medium ${ESTADO_CLASS[estado]}`}
    >
      {ESTADO_LABEL[estado]}
    </span>
  );
}

function AlertasBoard() {
  const params = useParams<{ id: string }>();
  const empresaId = params.id;
  const router = useRouter();

  const [empresa, setEmpresa] = useState<EmpresaAcceso | null>(null);
  const [rolesError, setRolesError] = useState<string | null>(null);

  const [anioMes, setAnioMes] = useState(mesActual);
  const [severidad, setSeveridad] = useState<Severidad | "">("");
  const [estadoFiltro, setEstadoFiltro] = useState<EstadoAlerta | "">("");
  const [regla, setRegla] = useState("");
  const [limit, setLimit] = useState(25);
  const [offset, setOffset] = useState(0);

  const [resumen, setResumen] = useState<AlertaResumen | null>(null);
  const [alertas, setAlertas] = useState<Alerta[]>([]);
  const [total, setTotal] = useState(0);
  const [ultimoCruce, setUltimoCruce] = useState<Cruce | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [prohibido, setProhibido] = useState(false);

  const [seleccionadaId, setSeleccionadaId] = useState<number | null>(null);
  const [transicion, setTransicion] = useState<Transicion | null>(null);
  const [motivo, setMotivo] = useState("");
  const [guardandoEstado, setGuardandoEstado] = useState(false);
  const [errorEstado, setErrorEstado] = useState<string | null>(null);
  const [mensajeEstado, setMensajeEstado] = useState<string | null>(null);

  const [cruceFase, setCruceFase] = useState<CruceFase>("idle");
  const [cruceMensaje, setCruceMensaje] = useState<string | null>(null);
  const pollSeq = useRef(0);

  const refrescar = useCallback(() => {
    setCargando(true);
    setRefreshKey((actual) => actual + 1);
  }, []);

  const manejarError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (err.status === 403) {
          setProhibido(true);
          return;
        }
        setError(err.message || "No se pudo cargar el tablero de alertas.");
        return;
      }
      setError("No se pudo cargar el tablero. Revisa la conexión con la API.");
    },
    [router],
  );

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
        const empresas = await pedir<EmpresaAcceso[]>("/empresas", authToken);
        if (cancelado) return;
        const encontrada = empresas.find((item) => item.id === empresaId) ?? null;
        setEmpresa(encontrada);
        if (encontrada === null) {
          setError("No tienes acceso a esta empresa.");
        }
      } catch (err) {
        if (cancelado) return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        setRolesError("No se pudieron cargar tus permisos para esta empresa.");
      }
    }

    void cargarEmpresa();
    return () => {
      cancelado = true;
    };
  }, [empresaId, router]);

  useEffect(() => {
    const controller = new AbortController();
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return () => controller.abort();
    }
    const authToken = token;

    async function cargarTablero() {
      try {
        const query = new URLSearchParams({
          anio_mes: anioMes,
          limit: String(limit),
          offset: String(offset),
        });
        if (severidad) query.set("severidad", severidad);
        if (estadoFiltro) query.set("estado", estadoFiltro);
        if (regla) query.set("codigo", regla);

        const [resumenData, listaData, cruceData] = await Promise.all([
          pedir<AlertaResumen>(
            `/empresas/${empresaId}/alertas/resumen?anio_mes=${anioMes}`,
            authToken,
            controller.signal,
          ),
          pedir<AlertaListResponse>(
            `/empresas/${empresaId}/alertas?${query.toString()}`,
            authToken,
            controller.signal,
          ),
          pedir<Cruce>(
            `/empresas/${empresaId}/periodos/${anioMes}/cruces/ultimo`,
            authToken,
            controller.signal,
          ).catch((err: unknown) => {
            if (err instanceof ApiError && err.status === 404) return null;
            throw err;
          }),
        ]);

        if (controller.signal.aborted) return;
        setResumen(resumenData);
        setAlertas(listaData.items);
        setTotal(listaData.total);
        setUltimoCruce(cruceData);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        manejarError(err);
      } finally {
        if (!controller.signal.aborted) setCargando(false);
      }
    }

    void cargarTablero();
    return () => controller.abort();
  }, [
    anioMes,
    empresaId,
    estadoFiltro,
    limit,
    manejarError,
    offset,
    refreshKey,
    regla,
    router,
    severidad,
  ]);

  useEffect(() => {
    return () => {
      pollSeq.current += 1;
    };
  }, []);

  const roles = useMemo(() => empresa?.roles ?? [], [empresa]);
  const reglasDisponibles = useMemo(
    () => Object.keys(resumen?.por_regla ?? {}).sort(),
    [resumen],
  );
  const alertaSeleccionada = useMemo(
    () => alertas.find((alerta) => alerta.id === seleccionadaId) ?? null,
    [alertas, seleccionadaId],
  );
  const transiciones = useMemo(
    () =>
      alertaSeleccionada
        ? transicionesDisponibles(alertaSeleccionada.estado, roles)
        : [],
    [alertaSeleccionada, roles],
  );
  const omitidas = useMemo(
    () => reglasOmitidasDelCruce(ultimoCruce),
    [ultimoCruce],
  );

  const porSeveridad = {
    roja: resumen?.por_severidad.roja ?? 0,
    ambar: resumen?.por_severidad.ambar ?? 0,
    verde: resumen?.por_severidad.verde ?? 0,
  };
  const pagina = Math.floor(offset / limit) + 1;
  const totalPaginas = Math.max(1, Math.ceil(total / limit));
  const cruceEnCurso = cruceFase === "encolando" || cruceFase === "esperando";

  function cambiarPeriodo(valor: string) {
    const limpio = valor.replace("-", "");
    if (!/^\d{6}$/.test(limpio)) return;
    pollSeq.current += 1;
    setAnioMes(limpio);
    setOffset(0);
    setSeleccionadaId(null);
    setTransicion(null);
    setMotivo("");
    setErrorEstado(null);
    setMensajeEstado(null);
    setAlertas([]);
    setResumen(null);
    setUltimoCruce(null);
    setCargando(true);
    setError(null);
    setProhibido(false);
    setCruceFase("idle");
    setCruceMensaje(null);
  }

  function cambiarSeveridad(valor: Severidad | "") {
    setSeveridad(valor);
    setOffset(0);
    setSeleccionadaId(null);
    setCargando(true);
  }

  function cambiarEstado(valor: EstadoAlerta | "") {
    setEstadoFiltro(valor);
    setOffset(0);
    setSeleccionadaId(null);
    setCargando(true);
  }

  function cambiarRegla(valor: string) {
    setRegla(valor);
    setOffset(0);
    setSeleccionadaId(null);
    setCargando(true);
  }

  function limpiarFiltros() {
    setSeveridad("");
    setEstadoFiltro("");
    setRegla("");
    setOffset(0);
    setSeleccionadaId(null);
    setCargando(true);
  }

  function cambiarPagina(nuevoOffset: number) {
    setOffset(Math.max(0, nuevoOffset));
    setSeleccionadaId(null);
    setCargando(true);
  }

  function cambiarLimite(nuevoLimite: number) {
    setLimit(nuevoLimite);
    setOffset(0);
    setSeleccionadaId(null);
    setCargando(true);
  }

  function seleccionarAlerta(alerta: Alerta) {
    setSeleccionadaId(alerta.id);
    setTransicion(null);
    setMotivo("");
    setErrorEstado(null);
    setMensajeEstado(null);
  }

  async function ejecutarCruce() {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    const secuencia = pollSeq.current + 1;
    pollSeq.current = secuencia;
    const idPrevio = ultimoCruce?.id ?? null;
    setCruceFase("encolando");
    setCruceMensaje("Encolando el cruce de comprobantes...");

    try {
      const response = await fetch(
        `${API_URL}/empresas/${empresaId}/periodos/${anioMes}/cruces`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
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
        throw new ApiError(
          response.status,
          detalle ?? "No se pudo encolar el cruce.",
        );
      }

      const body = (await response.json()) as CruceEncolado;
      setCruceFase("esperando");
      setCruceMensaje(
        body.estado === "ya_encolado"
          ? "El cruce ya estaba en cola. Esperando el resultado del worker..."
          : "Cruce encolado. Esperando el resultado del worker...",
      );

      const inicio = Date.now();
      const limiteMs = 120_000;
      while (Date.now() - inicio < limiteMs) {
        await dormir(2000);
        if (pollSeq.current !== secuencia) return;

        let actual: Cruce | null = null;
        try {
          actual = await pedir<Cruce>(
            `/empresas/${empresaId}/periodos/${anioMes}/cruces/ultimo`,
            token,
          );
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            actual = null;
          } else if (err instanceof ApiError && err.status === 401) {
            clearToken();
            router.replace("/login");
            return;
          } else if (err instanceof ApiError && err.status === 403) {
            setProhibido(true);
            return;
          } else {
            throw err;
          }
        }
        if (pollSeq.current !== secuencia) return;

        if (actual) {
          setUltimoCruce(actual);
          if (actual.id !== idPrevio && actual.estado === "procesada") {
            setCruceFase("listo");
            setCruceMensaje("Cruce terminado. Se actualizaron las alertas.");
            refrescar();
            return;
          }
          if (actual.estado === "error") {
            setCruceFase("error");
            setCruceMensaje(
              "El cruce terminó con error. Revisa el estado de las cargas y la bitácora.",
            );
            return;
          }
          if (actual.id !== idPrevio) {
            setCruceMensaje(`Cruce en estado "${actual.estado}"...`);
          } else {
            setCruceMensaje("Cruce en cola. Esperando que el worker lo tome...");
          }
        } else {
          setCruceMensaje("Cruce en cola. Esperando que el worker lo tome...");
        }
      }

      if (pollSeq.current === secuencia) {
        setCruceFase("timeout");
        setCruceMensaje(
          "El cruce sigue en proceso. Recarga la página en unos segundos para ver el resultado.",
        );
      }
    } catch (err) {
      if (pollSeq.current !== secuencia) return;
      setCruceFase("error");
      setCruceMensaje(
        err instanceof ApiError
          ? err.message
          : "No se pudo ejecutar el cruce. Revisa la conexión con la API y el worker.",
      );
    }
  }

  async function confirmarTransicion() {
    if (!alertaSeleccionada || !transicion) return;
    if (transicion.requiereMotivo && !motivo.trim()) {
      setErrorEstado("El motivo es obligatorio para esta transición.");
      return;
    }

    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    setGuardandoEstado(true);
    setErrorEstado(null);
    setMensajeEstado(null);
    try {
      const response = await fetch(
        `${API_URL}/alertas/${alertaSeleccionada.id}/estado`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            estado: transicion.estado,
            motivo: motivo.trim() || null,
          }),
        },
      );
      if (!response.ok) {
        if (response.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        if (response.status === 403) {
          setErrorEstado("Tu rol no permite realizar esta transición.");
          return;
        }
        const detalle = await leerDetalleError(response);
        setErrorEstado(
          detalle ??
            (response.status === 422
              ? "El motivo es obligatorio para esta transición."
              : "No se pudo cambiar el estado de la alerta."),
        );
        return;
      }

      setMensajeEstado(
        `La alerta quedó en estado "${ESTADO_LABEL[transicion.estado]}".`,
      );
      setTransicion(null);
      setMotivo("");
      refrescar();
    } catch {
      setErrorEstado("No se pudo cambiar el estado. Revisa la conexión con la API.");
    } finally {
      setGuardandoEstado(false);
    }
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
              ← Volver a mis empresas
            </Link>
            <LogoutButton />
          </div>
          <BrandText className="mt-4 block text-xs uppercase tracking-[0.18em] text-zinc-500" />
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">
            Alertas
          </h1>
        </header>
        <section
          role="alert"
          className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6"
        >
          <h2 className="font-semibold text-amber-900">
            No tienes permiso para ver las alertas internas
          </h2>
          <p className="mt-2 text-sm text-amber-900">
            El tablero de alertas está disponible solo para especialistas,
            revisores y administradores de FF. Si necesitas revisar una
            observación de tu empresa, contacta a tu asesor.
          </p>
        </section>
      </main>
    );
  }

  return (
    <main className="mx-auto min-h-screen w-full max-w-7xl bg-zinc-50 px-4 py-8 sm:px-6">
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
            Alertas{empresa ? ` · ${empresa.razon_social}` : ""}
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            {empresa ? `RUC ${empresa.ruc} · ` : ""}
            {etiquetaPeriodo(anioMes)} · cruces, filtros y seguimiento de
            observaciones.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/empresas/${empresaId}/cargas`}
            className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
          >
            Ver cargas
          </Link>
          <LogoutButton />
        </div>
      </header>

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="w-full max-w-xs space-y-1.5">
            <label
              htmlFor="periodo"
              className="text-sm font-medium text-zinc-800"
            >
              Período
            </label>
            <input
              id="periodo"
              type="month"
              value={`${anioMes.slice(0, 4)}-${anioMes.slice(4, 6)}`}
              onChange={(event) => cambiarPeriodo(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
            />
          </div>

          <div className="flex flex-col items-start gap-2 lg:items-end">
            <button
              type="button"
              onClick={() => void ejecutarCruce()}
              disabled={cruceEnCurso || !anioMes}
              className="rounded-lg bg-zinc-950 px-4 py-2.5 font-medium text-white transition hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {cruceEnCurso ? "Cruce en curso..." : "Ejecutar cruce"}
            </button>
            <p
              className={`text-sm ${
                cruceFase === "listo"
                  ? "text-emerald-700"
                  : cruceFase === "error" || cruceFase === "timeout"
                    ? "text-amber-700"
                    : "text-zinc-600"
              }`}
              aria-live="polite"
            >
              {cruceMensaje ??
                (ultimoCruce
                  ? `Último cruce: ${ultimoCruce.estado} · ${fechaHora(ultimoCruce.creado_en)}`
                  : "Aún no hay un cruce ejecutado en este período.")}
            </p>
          </div>
        </div>

        {ultimoCruce ? (
          <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-sm text-zinc-600">
            <span>
              Versión del motor:{" "}
              <strong className="font-medium text-zinc-900">
                {ultimoCruce.version_motor}
              </strong>
            </span>
            <span>
              Comprobantes:{" "}
              <strong className="font-medium text-zinc-900">
                {numeroResumen(ultimoCruce, "comprobantes") ?? "—"}
              </strong>
            </span>
            <span>
              Reglas ejecutadas:{" "}
              <strong className="font-medium text-zinc-900">
                {numeroResumen(ultimoCruce, "reglas_ejecutadas") ?? "—"}
              </strong>
            </span>
            <span>
              Alertas generadas:{" "}
              <strong className="font-medium text-zinc-900">
                {numeroResumen(ultimoCruce, "alertas") ?? "—"}
              </strong>
            </span>
          </div>
        ) : null}

        {ultimoCruce ? (
          <div className="mt-4 space-y-2">
            {ultimoCruce.resumen.padron_cargado === false ? (
              <div
                role="status"
                className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
              >
                <strong className="font-semibold">
                  El padrón SUNAT no está cargado.
                </strong>{" "}
                Las reglas que dependen del padrón no se ejecutaron; los
                resultados pueden estar incompletos.
              </div>
            ) : null}
            {omitidas.length > 0 ? (
              <div
                role="status"
                className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
              >
                <p className="font-semibold">Reglas omitidas en el cruce</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-5">
                  {omitidas.map((item) => (
                    <li key={`${item.codigo}-${item.version ?? ""}`}>
                      <span className="font-medium">{item.codigo}</span>
                      {item.version ? ` (v${item.version})` : ""}
                      {item.motivo ? `: ${item.motivo}` : ""}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : null}
      </section>

      <section className="mt-6" aria-label="Contadores por severidad">
        <div className="grid gap-3 sm:grid-cols-3">
          {SEVERIDADES.map((nivel) => {
            const activa = severidad === nivel;
            return (
              <button
                key={nivel}
                type="button"
                onClick={() => cambiarSeveridad(activa ? "" : nivel)}
                aria-pressed={activa}
                className={`rounded-2xl border p-5 text-left shadow-sm transition ${
                  activa
                    ? "border-zinc-950 ring-2 ring-zinc-950/10"
                    : "border-zinc-200 hover:border-zinc-400"
                } ${SEVERIDAD_CLASS[nivel]}`}
              >
                <p className="text-sm font-medium">{SEVERIDAD_LABEL[nivel]}</p>
                <p className="mt-2 text-3xl font-semibold tabular-nums">
                  {porSeveridad[nivel]}
                </p>
                <p className="mt-1 text-xs opacity-80">
                  {activa ? "Filtro activo · pulsa para quitar" : "Pulsa para filtrar"}
                </p>
              </button>
            );
          })}
        </div>
      </section>

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="space-y-1.5">
            <label
              htmlFor="severidad"
              className="text-sm font-medium text-zinc-800"
            >
              Severidad
            </label>
            <select
              id="severidad"
              value={severidad}
              onChange={(event) =>
                cambiarSeveridad(event.target.value as Severidad | "")
              }
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950"
            >
              <option value="">Todas</option>
              {SEVERIDADES.map((nivel) => (
                <option key={nivel} value={nivel}>
                  {SEVERIDAD_LABEL[nivel]}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="estado"
              className="text-sm font-medium text-zinc-800"
            >
              Estado
            </label>
            <select
              id="estado"
              value={estadoFiltro}
              onChange={(event) =>
                cambiarEstado(event.target.value as EstadoAlerta | "")
              }
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950"
            >
              <option value="">Todos</option>
              {ESTADOS.map((estado) => (
                <option key={estado} value={estado}>
                  {ESTADO_LABEL[estado]}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="regla"
              className="text-sm font-medium text-zinc-800"
            >
              Regla
            </label>
            <select
              id="regla"
              value={regla}
              onChange={(event) => cambiarRegla(event.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-zinc-950"
            >
              <option value="">Todas</option>
              {reglasDisponibles.map((codigo) => (
                <option key={codigo} value={codigo}>
                  {codigo}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-end">
            <button
              type="button"
              onClick={limpiarFiltros}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm font-medium text-zinc-900 hover:bg-zinc-100"
            >
              Limpiar filtros
            </button>
          </div>
        </div>
      </section>

      <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,1.55fr)_minmax(22rem,1fr)]">
        <section className="min-w-0 rounded-2xl border border-zinc-200 bg-white shadow-sm">
          <div className="flex flex-col gap-2 border-b border-zinc-200 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold text-zinc-950">Alertas</h2>
              <p className="text-sm text-zinc-600">
                {total} alerta{total === 1 ? "" : "s"} para{" "}
                {etiquetaPeriodo(anioMes)}
              </p>
            </div>
            <div className="flex items-center gap-2 text-sm text-zinc-600">
              <label htmlFor="limite">Filas por página</label>
              <select
                id="limite"
                value={limit}
                onChange={(event) => cambiarLimite(Number(event.target.value))}
                className="rounded-lg border border-zinc-300 px-2 py-1"
              >
                {[10, 25, 50].map((valor) => (
                  <option key={valor} value={valor}>
                    {valor}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {error ? (
            <p role="alert" className="px-5 py-4 text-sm text-red-600">
              {error}
            </p>
          ) : null}

          {cargando ? (
            <p className="px-5 py-4 text-sm text-zinc-600">Cargando alertas...</p>
          ) : null}

          {!cargando && !error && alertas.length === 0 ? (
            <p className="px-5 py-8 text-sm text-zinc-600">
              No hay alertas con los filtros seleccionados.
            </p>
          ) : null}

          {alertas.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[44rem] border-collapse text-left text-sm">
                <thead className="bg-zinc-50 text-xs uppercase tracking-wide text-zinc-500">
                  <tr>
                    <th className="px-4 py-3 font-medium">Severidad</th>
                    <th className="px-4 py-3 font-medium">Regla</th>
                    <th className="px-4 py-3 font-medium">Estado</th>
                    <th className="px-4 py-3 font-medium">Clave</th>
                    <th className="px-4 py-3 font-medium">Creada</th>
                    <th className="px-4 py-3 text-right font-medium">Detalle</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {alertas.map((alerta) => {
                    const activa = alerta.id === seleccionadaId;
                    return (
                      <tr
                        key={alerta.id}
                        className={activa ? "bg-zinc-50" : "hover:bg-zinc-50"}
                      >
                        <td className="px-4 py-3">
                          <BadgeSeveridad severidad={alerta.severidad} />
                        </td>
                        <td className="px-4 py-3">
                          <span className="font-medium text-zinc-900">
                            {alerta.regla_codigo}
                          </span>
                          <span className="ml-1 text-xs text-zinc-500">
                            v{alerta.regla_version}
                          </span>
                        </td>
                        <td className="px-4 py-3">
                          <BadgeEstado estado={alerta.estado} />
                        </td>
                        <td className="max-w-52 truncate px-4 py-3 text-zinc-600">
                          {alerta.clave}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-zinc-600">
                          {fechaHora(alerta.creada_en)}
                        </td>
                        <td className="px-4 py-3 text-right">
                          <button
                            type="button"
                            onClick={() => seleccionarAlerta(alerta)}
                            className="rounded-lg border border-zinc-300 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-zinc-100"
                          >
                            Ver
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}

          <div className="flex flex-col gap-2 border-t border-zinc-200 px-5 py-3 text-sm text-zinc-600 sm:flex-row sm:items-center sm:justify-between">
            <span>
              Página {pagina} de {totalPaginas}
              {total > 0
                ? ` · mostrando ${offset + 1}–${offset + alertas.length}`
                : ""}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => cambiarPagina(offset - limit)}
                className="rounded-lg border border-zinc-300 px-3 py-1.5 font-medium text-zinc-900 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Anterior
              </button>
              <button
                type="button"
                disabled={offset + limit >= total}
                onClick={() => cambiarPagina(offset + limit)}
                className="rounded-lg border border-zinc-300 px-3 py-1.5 font-medium text-zinc-900 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Siguiente
              </button>
            </div>
          </div>
        </section>

        <aside className="min-w-0 rounded-2xl border border-zinc-200 bg-white shadow-sm">
          {alertaSeleccionada ? (
            <div className="flex h-full flex-col">
              <div className="border-b border-zinc-200 px-5 py-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-950">
                      {alertaSeleccionada.regla_codigo}
                    </h2>
                    <p className="mt-1 text-sm text-zinc-600">
                      Alerta #{alertaSeleccionada.id} · regla v
                      {alertaSeleccionada.regla_version} ·{" "}
                      {etiquetaPeriodo(alertaSeleccionada.anio_mes)}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSeleccionadaId(null)}
                    aria-label="Cerrar detalle"
                    className="rounded-lg border border-zinc-300 px-2 py-1 text-sm text-zinc-600 hover:bg-zinc-100"
                  >
                    ✕
                  </button>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <BadgeSeveridad severidad={alertaSeleccionada.severidad} />
                  <BadgeEstado estado={alertaSeleccionada.estado} />
                </div>
              </div>

              <div className="space-y-5 px-5 py-4">
                <section>
                  <h3 className="text-sm font-semibold text-zinc-950">
                    Esperado vs encontrado
                  </h3>
                  <div className="mt-2 grid gap-3">
                    <div className="rounded-xl border border-zinc-200 p-3">
                      <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                        Esperado
                      </p>
                      <div className="mt-2 text-sm">
                        <ValorDetalle
                          valor={alertaSeleccionada.detalle.esperado}
                        />
                      </div>
                    </div>
                    <div className="rounded-xl border border-zinc-200 p-3">
                      <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                        Encontrado
                      </p>
                      <div className="mt-2 text-sm">
                        <ValorDetalle
                          valor={alertaSeleccionada.detalle.encontrado}
                        />
                      </div>
                    </div>
                  </div>
                </section>

                {Object.entries(alertaSeleccionada.detalle).some(
                  ([campo]) => campo !== "esperado" && campo !== "encontrado",
                ) ? (
                  <section>
                    <h3 className="text-sm font-semibold text-zinc-950">
                      Datos adicionales
                    </h3>
                    <dl className="mt-2 space-y-1.5 text-sm">
                      {Object.entries(alertaSeleccionada.detalle)
                        .filter(
                          ([campo]) =>
                            campo !== "esperado" && campo !== "encontrado",
                        )
                        .map(([campo, valor]) => (
                          <div
                            key={campo}
                            className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] gap-2"
                          >
                            <dt className="text-zinc-500">
                              {etiquetaCampo(campo)}
                            </dt>
                            <dd className="break-words text-zinc-800">
                              <ValorDetalle valor={valor} />
                            </dd>
                          </div>
                        ))}
                    </dl>
                  </section>
                ) : null}

                <section className="border-t border-zinc-200 pt-4">
                  <h3 className="text-sm font-semibold text-zinc-950">
                    Cambiar estado
                  </h3>
                  {rolesError ? (
                    <p className="mt-2 text-sm text-amber-700">{rolesError}</p>
                  ) : alertaSeleccionada.estado === "obsoleta" ? (
                    <p className="mt-2 text-sm text-zinc-600">
                      Una alerta obsoleta no se cambia manualmente.
                    </p>
                  ) : transiciones.length === 0 ? (
                    <p className="mt-2 text-sm text-zinc-600">
                      Tu rol no permite cambiar el estado de esta alerta.
                    </p>
                  ) : (
                    <div className="mt-3 space-y-3">
                      <div className="flex flex-wrap gap-2">
                        {transiciones.map((opcion) => (
                          <button
                            key={opcion.estado}
                            type="button"
                            onClick={() => {
                              setTransicion(opcion);
                              setMotivo("");
                              setErrorEstado(null);
                              setMensajeEstado(null);
                            }}
                            aria-pressed={transicion?.estado === opcion.estado}
                            className={`rounded-lg border px-3 py-1.5 text-sm font-medium ${
                              transicion?.estado === opcion.estado
                                ? "border-zinc-950 bg-zinc-950 text-white"
                                : "border-zinc-300 bg-white text-zinc-900 hover:bg-zinc-100"
                            }`}
                          >
                            {opcion.label}
                          </button>
                        ))}
                      </div>

                      {transicion ? (
                        <div className="rounded-xl border border-zinc-200 bg-zinc-50 p-3">
                          <label
                            htmlFor="motivo"
                            className="text-sm font-medium text-zinc-800"
                          >
                            Motivo
                            {transicion.requiereMotivo ? (
                              <span className="text-red-600"> *</span>
                            ) : (
                              <span className="text-zinc-500"> (opcional)</span>
                            )}
                          </label>
                          <textarea
                            id="motivo"
                            value={motivo}
                            onChange={(event) => setMotivo(event.target.value)}
                            rows={3}
                            className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm text-zinc-950 outline-none focus:border-zinc-950 focus:ring-2 focus:ring-zinc-950/10"
                            placeholder="Explica la decisión para la bitácora"
                          />
                          <div className="mt-2 flex flex-wrap gap-2">
                            <button
                              type="button"
                              onClick={() => void confirmarTransicion()}
                              disabled={guardandoEstado}
                              className="rounded-lg bg-zinc-950 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                              {guardandoEstado
                                ? "Guardando..."
                                : `Confirmar ${ESTADO_LABEL[transicion.estado]}`}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setTransicion(null);
                                setMotivo("");
                                setErrorEstado(null);
                              }}
                              disabled={guardandoEstado}
                              className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-900 hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-60"
                            >
                              Cancelar
                            </button>
                          </div>
                        </div>
                      ) : null}

                      {errorEstado ? (
                        <p role="alert" className="text-sm text-red-600">
                          {errorEstado}
                        </p>
                      ) : null}
                      {mensajeEstado ? (
                        <p className="text-sm text-emerald-700">{mensajeEstado}</p>
                      ) : null}
                    </div>
                  )}
                </section>
              </div>
            </div>
          ) : (
            <div className="p-6">
              <h2 className="text-lg font-semibold text-zinc-950">
                Detalle de la alerta
              </h2>
              <p className="mt-2 text-sm text-zinc-600">
                Selecciona una alerta en la tabla para ver lo esperado, lo
                encontrado y las transiciones disponibles para tu rol.
              </p>
            </div>
          )}
        </aside>
      </div>
    </main>
  );
}

export default function AlertasPage() {
  return (
    <Suspense fallback={<main className="p-8">Cargando...</main>}>
      <AlertasBoard />
    </Suspense>
  );
}
