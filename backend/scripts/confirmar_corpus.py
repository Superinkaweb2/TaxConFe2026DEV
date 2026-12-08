#!/usr/bin/env python3
"""Script interactivo para confirmar metadatos del corpus oficial.

Para cada .meta.yaml con verificado: false, muestra los datos y permite
completar/editar los campos. Solo con confirmación 's' pone verificado: true.
"""

import argparse
import re
import sys
from datetime import date
from pathlib import Path

import yaml

NIVEL_ETIQUETAS = {
    1: "Norma vigente",
    2: "Informe u oficio SUNAT",
    3: "RTF de observancia obligatoria",
    4: "Otra RTF o casación",
    5: "Boletín u opinión no citable",
}

TIPOS_FUENTE = {
    "norma",
    "informe_sunat",
    "oficio",
    "rtf_observancia",
    "rtf",
    "casacion",
    "boletin",
}

VALOR_COMPLETAR = "COMPLETAR"
VALOR_PENDIENTE = "PENDIENTE"

CAMPOS_FECHA = {"fecha_publicacion", "vigente_desde", "vigente_hasta"}


def validar_fecha(valor: str) -> bool:
    """Valida formato AAAA-MM-DD."""
    try:
        date.fromisoformat(valor)
        return True
    except ValueError:
        return False


def validar_url(valor: str) -> bool:
    """Valida URL http(s) o PENDIENTE."""
    if valor.strip().upper() == VALOR_PENDIENTE:
        return True
    return valor.startswith("http://") or valor.startswith("https://")


def leer_entrada(prompt: str, default: str = "") -> str:
    """Lee entrada del usuario con valor por defecto."""
    if default:
        prompt = f"{prompt} [{default}]: "
    else:
        prompt = f"{prompt}: "
    try:
        entrada = input(prompt).strip()
        return entrada if entrada else default
    except (EOFError, KeyboardInterrupt):
        print("\nInterrumpido por el usuario.")
        sys.exit(1)


def leer_entrada_opcional(prompt: str, default: str = "", validator=None, allow_empty: bool = False) -> str:
    """Lee entrada opcional con validación. Retorna cadena vacía si se presiona Enter."""
    while True:
        entrada = leer_entrada(prompt, default)
        if not entrada:
            if allow_empty:
                return ""
            # Si no se permite vacío, seguimos pidiendo
            continue
        if validator is None or validator(entrada):
            return entrada
        print("  Valor inválido. Intente de nuevo.")


def confirmar_si_no(prompt: str) -> bool:
    """Pide confirmación s/n."""
    while True:
        entrada = input(f"{prompt} (s/n): ").strip().lower()
        if entrada in ("s", "si", "sí"):
            return True
        if entrada in ("n", "no"):
            return False
        print("  Responda 's' o 'n'.")


def mostrar_metadatos(meta: dict, archivo: Path) -> None:
    """Muestra los metadatos formateados."""
    print(f"\n{'='*60}")
    print(f"Archivo: {archivo.name}")
    print(f"{'='*60}")
    print(f"Título:       {meta.get('titulo', '')}")
    print(f"Número:       {meta.get('numero', '')}")
    nivel = meta.get('nivel', '')
    etiqueta = NIVEL_ETIQUETAS.get(nivel, 'Desconocido')
    print(f"Nivel:        {nivel} — {etiqueta}")
    print(f"Tipo:         {meta.get('tipo', '')}")
    print(f"Fecha publ.:  {meta.get('fecha_publicacion', '')}")
    print(f"Vigente desde: {meta.get('vigente_desde', '')}")
    print(f"Vigente hasta: {meta.get('vigente_hasta', '')}")
    print(f"URL oficial:  {meta.get('url_oficial', '')}")
    print(f"Archivo:      {meta.get('archivo', '')}")


def validar_metadatos(meta: dict, documento: Path | None) -> list[str]:
    """Valida lo mínimo para confirmar; los campos opcionales pueden faltar."""
    errores: list[str] = []
    titulo = meta.get("titulo")
    if (
        not isinstance(titulo, str)
        or not titulo.strip()
        or titulo.strip().upper() in (VALOR_PENDIENTE, VALOR_COMPLETAR)
    ):
        errores.append("titulo debe ser texto no vacío.")

    nivel = meta.get("nivel")
    if type(nivel) is not int or not 1 <= nivel <= 5:
        errores.append("nivel debe ser un entero entre 1 y 5.")
    if meta.get("tipo") not in TIPOS_FUENTE:
        errores.append("tipo no pertenece a la lista permitida.")
    if not isinstance(meta.get("es_prueba"), bool):
        errores.append("es_prueba debe ser true o false.")

    for campo, valor in meta.items():
        if isinstance(valor, str) and VALOR_COMPLETAR in valor:
            errores.append(f"{campo} todavía contiene {VALOR_COMPLETAR}.")

    url = meta.get("url_oficial")
    url_texto = url.strip() if isinstance(url, str) else ""
    url_valida = bool(url_texto) and url_texto.upper() != VALOR_PENDIENTE
    archivo = meta.get("archivo")
    archivo_texto = archivo.strip() if isinstance(archivo, str) else ""
    archivo_valido = bool(archivo_texto) and archivo_texto.upper() != VALOR_PENDIENTE
    documento_local = (
        documento is not None
        and documento.exists()
        and documento.suffix.lower() in {".pdf", ".txt", ".md"}
    )
    if not (url_valida or archivo_valido or documento_local):
        errores.append("falta url_oficial o archivo local.")
    elif url_valida and not (url_texto.startswith("http://") or url_texto.startswith("https://")):
        errores.append("url_oficial debe empezar con http:// o https://.")

    for campo in CAMPOS_FECHA:
        valor = meta.get(campo)
        if valor in (None, ""):
            continue
        if isinstance(valor, date):
            continue
        if isinstance(valor, str) and valor.strip().upper() == VALOR_PENDIENTE:
            continue
        if not isinstance(valor, str) or not validar_fecha(valor.strip()):
            errores.append(f"{campo} debe tener formato AAAA-MM-DD.")

    desde = meta.get("vigente_desde")
    hasta = meta.get("vigente_hasta")
    if (
        isinstance(desde, str)
        and isinstance(hasta, str)
        and validar_fecha(desde.strip())
        and validar_fecha(hasta.strip())
        and hasta.strip() < desde.strip()
    ):
        errores.append("vigente_hasta no puede ser anterior a vigente_desde.")

    return errores


def main(ruta_base: Path) -> int:
    archivos = sorted(
        f
        for f in ruta_base.rglob("*.meta.yaml")
        if "no_usar" not in f.parts
    )

    if not archivos:
        print("No se encontraron archivos .meta.yaml para revisar.")
        return 0

    print(f"Se revisarán {len(archivos)} archivo(s) en {ruta_base}")

    for archivo_meta in archivos:
        # Leer el YAML preservando orden y comentarios no es trivial con yaml,
        # así que leemos como texto y parseamos.
        texto = archivo_meta.read_text(encoding="utf-8")
        meta = yaml.safe_load(texto)

        if meta.get("verificado") is True:
            print(f"\n>>  Saltando {archivo_meta.name} (ya verificado)")
            continue

        # Buscar el archivo de documento asociado
        doc_stem = archivo_meta.stem.replace(".meta", "")
        doc_candidates = list(archivo_meta.parent.glob(f"{doc_stem}.*"))
        doc_archivo = None
        for ext in [".pdf", ".txt", ".md"]:
            cand = archivo_meta.parent / f"{doc_stem}{ext}"
            if cand.exists():
                doc_archivo = cand
                break

        mostrar_metadatos(meta, doc_archivo or archivo_meta)

        # Para cada campo en COMPLETAR, pedir valor. Los opcionales admiten vacío.
        for campo, valor in list(meta.items()):
            if not isinstance(valor, str) or VALOR_COMPLETAR not in valor:
                continue
            if campo in ("nivel", "tipo"):
                continue
            requerido = campo == "titulo"
            if campo in CAMPOS_FECHA:
                entrada = leer_entrada_opcional(
                    f"  {campo} (AAAA-MM-DD, Enter para vacío)",
                    default="",
                    validator=validar_fecha,
                    allow_empty=not requerido,
                )
            elif campo == "url_oficial":
                entrada = leer_entrada_opcional(
                    f"  {campo} (URL o Enter para PENDIENTE)",
                    default="",
                    validator=validar_url,
                    allow_empty=True,
                )
            else:
                entrada = leer_entrada_opcional(
                    f"  {campo} (Enter para vacío)",
                    default="",
                    allow_empty=not requerido,
                )

            if campo == "url_oficial" and not entrada:
                meta[campo] = VALOR_PENDIENTE
            elif entrada:
                meta[campo] = entrada
            else:
                meta[campo] = ""

        # Permitir cambiar nivel; si no es válido, exigir uno nuevo.
        print(f"\n  Nivel actual: {meta.get('nivel')} — {NIVEL_ETIQUETAS.get(meta.get('nivel'), '')}")
        nivel_valido = (
            type(meta.get("nivel")) is int and 1 <= meta["nivel"] <= 5
        )
        while True:
            entrada = leer_entrada("  Nuevo nivel (1-5, Enter para mantener)", default="")
            if not entrada:
                if nivel_valido:
                    break
                print("  Debe indicar un nivel entre 1 y 5.")
                continue
            try:
                nuevo_nivel = int(entrada)
                if 1 <= nuevo_nivel <= 5:
                    meta["nivel"] = nuevo_nivel
                    nivel_valido = True
                    break
                print("  El nivel debe estar entre 1 y 5.")
            except ValueError:
                print("  Ingrese un número entero.")

        # Permitir cambiar tipo; si no es válido, exigir uno nuevo.
        print(f"  Tipo actual: {meta.get('tipo')}")
        print(f"  Tipos válidos: {', '.join(sorted(TIPOS_FUENTE))}")
        while True:
            entrada = leer_entrada("  Nuevo tipo (Enter para mantener)", default="")
            if not entrada:
                if meta.get("tipo") in TIPOS_FUENTE:
                    break
                print("  Debe indicar un tipo válido.")
                continue
            if entrada in TIPOS_FUENTE:
                meta["tipo"] = entrada
                break
            print("  Tipo no válido.")

        errores = validar_metadatos(meta, doc_archivo)
        if errores:
            print("\n  No se puede confirmar este archivo:")
            for error in errores:
                print(f"    - {error}")
            print(f"  [NO] Sin cambios: {archivo_meta.name}")
            continue

        # Pregunta final de confirmación
        print()
        if confirmar_si_no("¿Los datos coinciden con el PDF?"):
            meta["verificado"] = True
            # Guardar YAML
            # Usamos yaml.dump para escribir; perdemos comentarios pero es funcional
            archivo_meta.write_text(
                yaml.dump(meta, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            print(f"  [OK] Marcado como verificado: {archivo_meta.name}")
        else:
            print(f"  [NO] Sin cambios: {archivo_meta.name}")

    print("\nProceso completado.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Confirma metadatos del corpus oficial interactivo."
    )
    parser.add_argument(
        "--ruta",
        type=Path,
        default=Path("corpus/oficial"),
        help="Carpeta raíz del corpus oficial (por defecto: corpus/oficial)",
    )
    args = parser.parse_args()

    try:
        sys.exit(main(args.ruta.resolve()))
    except KeyboardInterrupt:
        print("\nInterrumpido.")
        sys.exit(1)