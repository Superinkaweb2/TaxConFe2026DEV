"""Genera junto a un documento una plantilla de metadatos NO verificada."""

import argparse
from pathlib import Path

PLANTILLA = """# Completa todos los campos obligatorios con datos comprobados por una persona.
# No inventes metadatos. Mientras verificado no sea true, la fuente no se ingesta.
nivel:  # entero de 1 a 5
tipo:  # norma | informe_sunat | oficio | rtf_observancia | rtf | casacion | boletin
titulo: ""
numero: ""
emisor: ""
sigla:  # opcional
fecha_publicacion:  # AAAA-MM-DD
vigente_desde:  # AAAA-MM-DD
vigente_hasta:  # opcional; AAAA-MM-DD
url_oficial: ""
tema:  # opcional
postura:  # opcional
es_prueba: false
verificado: false
"""


def main(archivo: Path) -> int:
    if not archivo.is_file():
        raise SystemExit(f"No existe el documento: {archivo}")
    if archivo.suffix.lower() not in {".txt", ".md", ".pdf"}:
        raise SystemExit("El documento debe ser .txt, .md o .pdf.")
    destino = archivo.with_suffix(".meta.yaml")
    if destino.exists():
        raise SystemExit(f"Ya existe; no se sobrescribe: {destino}")
    destino.write_text(PLANTILLA, encoding="utf-8")
    print(f"Plantilla creada: {destino}")
    print("Completa los campos y cambia verificado a true solo tras revisarlos.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archivo", type=Path)
    args = parser.parse_args()
    raise SystemExit(main(args.archivo))
