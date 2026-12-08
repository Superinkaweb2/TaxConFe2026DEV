"""Genera junto a un documento una plantilla de metadatos NO verificada."""

import argparse
from pathlib import Path

PLANTILLA = """# Completa nivel, tipo y titulo. Los demás campos son opcionales: déjalos
# vacíos si no los has comprobado; no inventes metadatos. Mientras verificado
# no sea true, la fuente no se ingesta.
nivel:  # entero de 1 a 5 (obligatorio)
tipo:  # norma | informe_sunat | oficio | rtf_observancia | rtf | casacion | boletin (obligatorio)
titulo: ""  # obligatorio
numero: ""  # opcional
emisor: ""  # opcional
sigla:  # opcional
fecha_publicacion:  # opcional; AAAA-MM-DD
vigente_desde:  # opcional; AAAA-MM-DD
vigente_hasta:  # opcional; AAAA-MM-DD
url_oficial: ""  # opcional si el PDF está en el corpus
archivo: ""  # opcional; ruta relativa del documento local
tema:  # opcional
postura:  # opcional
es_prueba: false  # obligatorio
verificado: false  # obligatorio; solo un script tras confirmación humana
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
