"""Validación de formato y contenido antes del antivirus.

La extensión nunca basta: se comprueban los bytes mágicos y, en ZIP (docx/xlsx),
el contenido real del contenedor. Ninguna función aquí extrae texto: solo decide
si el archivo puede pasar al escaneo.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

# Se concatena en tiempo de ejecución para que ningún archivo .py contenga la
# cadena completa (los antivirus la detectan incluso en código fuente).
EICAR = (
    "X5O!P%@AP[4"
    + r"\PZX54(P^)7CC)7}$"
    + "EICAR-STANDARD-"
    + "ANTIVIRUS-TEST-FILE!"
    + "$H+H*"
)

PERMITIDAS = {
    ".pdf": "application/pdf",
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".csv": "text/csv",
}
# Se declaran explícitamente para no depender de una lista negra incompleta.
BLOQUEADAS = {
    ".xlsm", ".docm", ".doc", ".xls", ".exe", ".dll", ".so", ".scr", ".com",
    ".msi", ".bat", ".cmd", ".ps1", ".sh", ".vbs", ".js", ".jar", ".py",
    ".zip", ".rar", ".7z", ".ppt", ".pptx", ".rtf", ".html", ".svg",
}


class ErrorArchivo(ValueError):
    def __init__(self, codigo: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje


def sanitizar_nombre(nombre: str) -> str:
    """Solo para mostrar en la BD/UI: nunca se usa como clave de almacenamiento."""
    basename = Path(nombre.replace("\\", "/")).name.strip()
    basename = re.sub(r"[\x00-\x1f]", "", basename)
    return basename[:200] or "archivo"


def extension_de(nombre: str) -> str:
    return Path(sanitizar_nombre(nombre)).suffix.lower()


def _validar_zip(
    origen: bytes | Path,
    max_descomprimido: int,
    max_entradas: int,
    extensión: str,
) -> None:
    try:
        with zipfile.ZipFile(origen) as archivo:
            entradas = archivo.infolist()
            if len(entradas) > max_entradas:
                raise ErrorArchivo(
                    "ZIP_MUCHAS_ENTRADAS",
                    "El archivo tiene demasiadas entradas internas.",
                )
            total = sum(entrada.file_size for entrada in entradas)
            if total > max_descomprimido:
                raise ErrorArchivo(
                    "BOMBA_DESCOMPRESION",
                    "El tamaño descomprimido supera el límite permitido.",
                )
            if any(entrada.flag_bits & 0x1 for entrada in entradas):
                raise ErrorArchivo(
                    "ZIP_CIFRADO", "El archivo interno está cifrado."
                )
            tipos = b"".join(
                archivo.read(nombre)
                for nombre in ("[Content_Types].xml",)
                if nombre in archivo.namelist()
            ).lower()
            if b"macroenabled" in tipos:
                raise ErrorArchivo(
                    "MACROS", "El documento contiene macros; no está permitido."
                )
            nombres = set(archivo.namelist())
            if extensión == ".docx" and "word/document.xml" not in nombres:
                raise ErrorArchivo("TIPO_NO_COINCIDE", "No es un DOCX válido.")
            if extensión == ".xlsx" and "xl/workbook.xml" not in nombres:
                raise ErrorArchivo("TIPO_NO_COINCIDE", "No es un XLSX válido.")
            if "[Content_Types].xml" not in nombres:
                raise ErrorArchivo("TIPO_NO_COINCIDE", "Contenedor no reconocido.")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ErrorArchivo(
            "TIPO_NO_COINCIDE", "El contenido no coincide con la extensión."
        ) from exc


def validar_flujo_abierto(
    flujo,
    nombre: str,
    size: int,
    max_bytes: int,
    max_descomprimido: int,
    max_entradas: int,
) -> tuple[str, str, int]:
    """Valida desde el propio upload (ya abierto y seekable), sin reabrir disco."""
    if size > max_bytes:
        raise ErrorArchivo(
            "DEMASIADO_GRANDE",
            f"El archivo supera el límite de {max_bytes // (1024 * 1024)} MB.",
        )
    if size == 0:
        raise ErrorArchivo("VACIO", "El archivo está vacío.")
    extensión = extension_de(nombre)
    if extensión in BLOQUEADAS:
        raise ErrorArchivo(
            "FORMATO_BLOQUEADO",
            "Ese formato está bloqueado (macros, ejecutables o scripts).",
        )
    mime = PERMITIDAS.get(extensión)
    if mime is None:
        raise ErrorArchivo(
            "FORMATO_NO_PERMITIDO", "Solo se admiten PDF, DOCX, XLSX, TXT y CSV."
        )

    flujo.seek(0)
    inicio = flujo.read(8)
    if extensión == ".pdf" and not inicio.startswith(b"%PDF-"):
        raise ErrorArchivo("TIPO_NO_COINCIDE", "No es un PDF válido.")
    if extensión in {".txt", ".csv"}:
        if b"\x00" in inicio:
            raise ErrorArchivo("TIPO_NO_COINCIDE", "El archivo no es texto.")
        import codecs

        decodificador = codecs.getincrementaldecoder("utf-8-sig")()
        flujo.seek(0)
        try:
            while bloque := flujo.read(128 * 1024):
                decodificador.decode(bloque)
            decodificador.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            raise ErrorArchivo("TIPO_NO_COINCIDE", "El texto no está en UTF-8.") from exc
    if extensión in {".docx", ".xlsx"}:
        if not inicio.startswith(b"PK\x03\x04"):
            raise ErrorArchivo(
                "TIPO_NO_COINCIDE", "No es un documento de Office válido."
            )
        _validar_zip(flujo, max_descomprimido, max_entradas, extensión)
    return extensión, mime, size


def validar_archivo(
    nombre: str,
    datos: bytes,
    max_bytes: int,
    max_descomprimido: int,
    max_entradas: int,
) -> tuple[str, str]:
    """Devuelve (extensión, MIME) o lanza ErrorArchivo con código estable."""
    if len(datos) > max_bytes:
        raise ErrorArchivo(
            "DEMASIADO_GRANDE",
            f"El archivo supera el límite de {max_bytes // (1024 * 1024)} MB.",
        )
    if not datos:
        raise ErrorArchivo("VACIO", "El archivo está vacío.")

    extensión = extension_de(nombre)
    if extensión in BLOQUEADAS:
        raise ErrorArchivo(
            "FORMATO_BLOQUEADO",
            "Ese formato está bloqueado (macros, ejecutables o scripts).",
        )
    mime = PERMITIDAS.get(extensión)
    if mime is None:
        raise ErrorArchivo(
            "FORMATO_NO_PERMITIDO",
            "Solo se admiten PDF, DOCX, XLSX, TXT y CSV.",
        )

    inicio = datos[:8]
    if extensión == ".pdf" and not datos.startswith(b"%PDF-"):
        raise ErrorArchivo("TIPO_NO_COINCIDE", "No es un PDF válido.")
    if extensión == ".txt" or extensión == ".csv":
        if b"\x00" in datos:
            raise ErrorArchivo("TIPO_NO_COINCIDE", "El archivo no es texto.")
        try:
            datos.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ErrorArchivo(
                "TIPO_NO_COINCIDE", "El texto no está en UTF-8."
            ) from exc
    if extensión in {".docx", ".xlsx"}:
        if not inicio.startswith(b"PK\x03\x04"):
            raise ErrorArchivo(
                "TIPO_NO_COINCIDE", "No es un documento de Office válido."
            )
        _validar_zip(datos, max_descomprimido, max_entradas, extensión)
    return extensión, mime
