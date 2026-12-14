import assert from "node:assert/strict";
import test from "node:test";

import {
  citasDisponibles,
  numeroDeFragmento,
  segmentosConMarcadores,
} from "./marcadores.ts";

test("convierte [F#] y formas sueltas F2/F8 en marcadores clicables", () => {
  const disponibles = citasDisponibles([
    { fragmento_id: "F1" },
    { fragmento_id: "F8" },
  ]);

  assert.deepEqual(
    segmentosConMarcadores("La ley [F1] y el informe F8.", disponibles),
    [
      { tipo: "texto", texto: "La ley " },
      { tipo: "marcador", etiqueta: "F1", numero: 1 },
      { tipo: "texto", texto: " y el informe " },
      { tipo: "marcador", etiqueta: "F8", numero: 8 },
      { tipo: "texto", texto: "." },
    ],
  );
});

test("oculta los marcadores sin cita disponible", () => {
  const disponibles = citasDisponibles([{ fragmento_id: "F8" }]);
  const segmentos = segmentosConMarcadores(
    "La ley [F1] y el informe F2 dice F8.",
    disponibles,
  );
  const marcadores = segmentos.filter(
    (segmento) => segmento.tipo === "marcador",
  );

  assert.deepEqual(marcadores, [
    { tipo: "marcador", etiqueta: "F8", numero: 8 },
  ]);
  const textoVisible = segmentos
    .filter((segmento) => segmento.tipo === "texto")
    .map((segmento) => (segmento.tipo === "texto" ? segmento.texto : ""))
    .join("");
  assert.equal(textoVisible.includes("F1"), false);
  assert.equal(textoVisible.includes("F2"), false);
});

test("no altera texto sin marcadores ni confunde F12 o PDF1", () => {
  const disponibles = citasDisponibles([
    { fragmento_id: "F1" },
    { fragmento_id: "F2" },
    { fragmento_id: "F8" },
  ]);

  assert.deepEqual(segmentosConMarcadores("Texto normal sin citas.", disponibles), [
    { tipo: "texto", texto: "Texto normal sin citas." },
  ]);
  assert.deepEqual(
    segmentosConMarcadores("El PDF1 y F12 no son marcadores.", disponibles),
    [{ tipo: "texto", texto: "El PDF1 y F12 no son marcadores." }],
  );
});

test("reconoce solo identificadores F1..F8", () => {
  assert.equal(numeroDeFragmento("F3"), 3);
  assert.equal(numeroDeFragmento("f8"), 8);
  assert.equal(numeroDeFragmento("F9"), null);
  assert.equal(numeroDeFragmento("otro"), null);
});
