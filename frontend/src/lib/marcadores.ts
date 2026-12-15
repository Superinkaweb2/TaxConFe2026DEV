export type CitaConMarcador = {
  fragmento_id: string;
};

export type SegmentoRespuesta =
  | { tipo: "texto"; texto: string }
  | { tipo: "marcador"; etiqueta: string; numero: number }
  | { tipo: "enlace"; texto: string; url: string };

export function numeroDeFragmento(fragmentoId: string): number | null {
  const coincidencia = /^F([1-8])$/i.exec(fragmentoId.trim());
  return coincidencia ? Number(coincidencia[1]) : null;
}

export function citasDisponibles(
  citas: ReadonlyArray<CitaConMarcador>,
): Set<number> {
  const numeros = new Set<number>();
  for (const cita of citas) {
    const numero = numeroDeFragmento(cita.fragmento_id);
    if (numero !== null) numeros.add(numero);
  }
  return numeros;
}

// Solo se hacen clicables los enlaces http(s); cualquier otro esquema se deja
// como texto para no convertirlo en una navegación ejecutable.
const PATRON_ENLACE = /https?:\/\/[^\s<>"'`)\]]+/gi;

export function esEnlaceSeguro(url: string): boolean {
  return /^https?:\/\//i.test(url.trim());
}

function agregarTexto(parte: string, segmentos: SegmentoRespuesta[]): void {
  if (!parte) return;
  const ultimo = segmentos[segmentos.length - 1];
  if (ultimo && ultimo.tipo === "texto") {
    ultimo.texto += parte;
  } else {
    segmentos.push({ tipo: "texto", texto: parte });
  }
}

/** Divide el texto en partes y convierte las URL http(s) en enlaces. */
function agregarConEnlaces(
  parte: string,
  segmentos: SegmentoRespuesta[],
): void {
  if (!parte) return;
  PATRON_ENLACE.lastIndex = 0;
  let ultimoIndice = 0;
  let coincidencia: RegExpExecArray | null;
  while ((coincidencia = PATRON_ENLACE.exec(parte)) !== null) {
    let url = coincidencia[0];
    // Quita la puntuación final que no pertenece a la URL.
    const sobrante = url.match(/[.,;:!?]+$/);
    if (sobrante) url = url.slice(0, url.length - sobrante[0].length);
    if (!esEnlaceSeguro(url)) continue;
    agregarTexto(parte.slice(ultimoIndice, coincidencia.index), segmentos);
    segmentos.push({ tipo: "enlace", texto: url, url });
    ultimoIndice = coincidencia.index + url.length;
  }
  agregarTexto(parte.slice(ultimoIndice), segmentos);
}

export function segmentosConMarcadores(
  texto: string,
  disponibles: ReadonlySet<number>,
): SegmentoRespuesta[] {
  const segmentos: SegmentoRespuesta[] = [];
  const patronMarcador = /\[F(\d+)\]|\bF([1-8])\b/gi;
  let ultimoIndice = 0;
  let coincidencia: RegExpExecArray | null;
  while ((coincidencia = patronMarcador.exec(texto)) !== null) {
    agregarConEnlaces(texto.slice(ultimoIndice, coincidencia.index), segmentos);
    const numero = Number(coincidencia[1] ?? coincidencia[2]);
    if (disponibles.has(numero)) {
      segmentos.push({
        tipo: "marcador",
        etiqueta: `F${numero}`,
        numero,
      });
    }
    ultimoIndice = patronMarcador.lastIndex;
  }
  agregarConEnlaces(texto.slice(ultimoIndice), segmentos);
  return segmentos;
}
