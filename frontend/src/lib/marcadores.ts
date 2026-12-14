export type CitaConMarcador = {
  fragmento_id: string;
};

export type SegmentoRespuesta =
  | { tipo: "texto"; texto: string }
  | { tipo: "marcador"; etiqueta: string; numero: number };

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

export function segmentosConMarcadores(
  texto: string,
  disponibles: ReadonlySet<number>,
): SegmentoRespuesta[] {
  const segmentos: SegmentoRespuesta[] = [];
  const agregarTexto = (parte: string) => {
    if (!parte) return;
    const ultimo = segmentos[segmentos.length - 1];
    if (ultimo && ultimo.tipo === "texto") {
      ultimo.texto += parte;
    } else {
      segmentos.push({ tipo: "texto", texto: parte });
    }
  };

  const patron = /\[F(\d+)\]|\bF([1-8])\b/gi;
  let ultimoIndice = 0;
  let coincidencia: RegExpExecArray | null;
  while ((coincidencia = patron.exec(texto)) !== null) {
    agregarTexto(texto.slice(ultimoIndice, coincidencia.index));
    const numero = Number(coincidencia[1] ?? coincidencia[2]);
    if (disponibles.has(numero)) {
      segmentos.push({
        tipo: "marcador",
        etiqueta: `F${numero}`,
        numero,
      });
    }
    ultimoIndice = patron.lastIndex;
  }
  agregarTexto(texto.slice(ultimoIndice));
  return segmentos;
}
