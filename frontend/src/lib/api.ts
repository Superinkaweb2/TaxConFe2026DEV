export const API_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ||
  "http://localhost:8000";

/**
 * Llama a la API agregando la cabecera que evita la advertencia del plan
 * gratuito de ngrok. Úsala para todas las peticiones desde el navegador.
 */
export async function apiFetch(
  ruta: string,
  init: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("ngrok-skip-browser-warning", "true");
  return fetch(`${API_URL}${ruta}`, { ...init, headers });
}

/** Extrae el mensaje legible de un error FastAPI/Pydantic. */
export async function apiErrorMessage(
  response: Response,
  fallback: string,
): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      const mensajes = body.detail
        .map((item) => {
          if (
            item !== null &&
            typeof item === "object" &&
            "msg" in item &&
            typeof item.msg === "string"
          ) {
            return item.msg;
          }
          return null;
        })
        .filter((item): item is string => item !== null);
      if (mensajes.length > 0) return mensajes.join(" · ");
    }
  } catch {
    // La respuesta no era JSON; se usa el mensaje genérico.
  }
  return fallback;
}

export type EventoSSE = {
  evento: string;
  datos: unknown;
};

function procesarBloqueSSE(
  bloque: string,
  onEvento: (evento: string, datos: unknown) => void,
): void {
  let evento = "message";
  const datos: string[] = [];

  for (const linea of bloque.split("\n")) {
    if (linea.startsWith("event:")) {
      evento = linea.slice("event:".length).trim();
    } else if (linea.startsWith("data:")) {
      datos.push(linea.slice("data:".length).trimStart());
    }
  }

  if (datos.length === 0) return;

  const texto = datos.join("\n");
  let payload: unknown = texto;
  try {
    payload = JSON.parse(texto);
  } catch {
    // Si el servidor envía texto plano, se entrega tal cual.
  }
  onEvento(evento, payload);
}

/**
 * Consume un stream SSE con `fetch`, para poder enviar las mismas cabeceras
 * que el resto de llamadas (EventSource no permite agregar cabeceras).
 */
export async function apiStreamSSE(
  ruta: string,
  token: string,
  onEvento: (evento: string, datos: unknown) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await apiFetch(ruta, {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "text/event-stream",
    },
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`La API devolvió HTTP ${response.status}.`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");

      let corte = buffer.indexOf("\n\n");
      while (corte !== -1) {
        procesarBloqueSSE(buffer.slice(0, corte), onEvento);
        buffer = buffer.slice(corte + 2);
        corte = buffer.indexOf("\n\n");
      }
    }
  } finally {
    reader.releaseLock();
  }
}
