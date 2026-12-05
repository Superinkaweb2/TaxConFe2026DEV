from __future__ import annotations

import re
from pathlib import Path

from pypdf import PdfWriter

from scripts.inventario_corpus import generar_inventario


def _escapar_pdf(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_con_texto(lineas: list[str]) -> bytes:
    """PDF mínimo con texto, generado en memoria para no usar PDF reales."""
    contenido = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
    for indice, linea in enumerate(lineas):
        if indice:
            contenido.append("T*")
        contenido.append(f"({_escapar_pdf(linea)}) Tj")
    contenido.append("ET")
    stream = ("\n".join(contenido) + "\n").encode("latin-1")

    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        (
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"endstream"
        ),
        (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"
        ),
    ]

    salida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for numero, objeto in enumerate(objetos, 1):
        offsets.append(len(salida))
        salida += f"{numero} 0 obj\n".encode() + objeto + b"\nendobj\n"
    inicio_xref = len(salida)
    salida += f"xref\n0 {len(objetos) + 1}\n".encode()
    salida += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        salida += f"{offset:010d} 00000 n \n".encode()
    salida += (
        f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\n"
        f"startxref\n{inicio_xref}\n%%EOF\n"
    ).encode()
    return bytes(salida)


def test_inventario_formato_escaneado_y_campos_vacios(tmp_path: Path) -> None:
    texto = _pdf_con_texto(
        [
            "Decreto Supremo N 123",
            "Resolución del Tribunal Fiscal N 45",
            "Texto Único Ordenado de la Ley N 1",
            "Artículo 1. Texto de prueba.",
            "Fecha: 01/02/2023 y 5 de enero de 2023.",
            "Artículo 2. " + "Texto de prueba. " * 30,
        ]
    )
    (tmp_path / "texto.pdf").write_bytes(texto)

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with (tmp_path / "escaneado.pdf").open("wb") as archivo:
        writer.write(archivo)

    (tmp_path / "roto.pdf").write_bytes(b"esto no es un PDF")

    destino, total, errores = generar_inventario(tmp_path)
    contenido = destino.read_text(encoding="utf-8")

    assert destino == tmp_path / "INVENTARIO.md"
    assert total == 3
    assert errores == 1
    assert contenido.startswith("# Inventario del corpus oficial")
    assert "## escaneado.pdf" in contenido
    assert "## roto.pdf" in contenido
    assert "## texto.pdf" in contenido

    seccion_texto = contenido.split("## texto.pdf", 1)[1].split("## ", 1)[0]
    seccion_escaneado = contenido.split("## escaneado.pdf", 1)[1].split("## ", 1)[0]
    seccion_roto = contenido.split("## roto.pdf", 1)[1]

    assert "**Páginas:** 1" in seccion_texto
    assert "**Tamaño:**" in seccion_texto
    assert "MB" in seccion_texto
    assert re.search(
        r"\*\*SHA-256 \(primeros 12\):\*\* [0-9a-f]{12}", seccion_texto
    )
    assert "Decreto Supremo N 123" in seccion_texto
    assert "Resolución del Tribunal Fiscal N 45" in seccion_texto
    assert "Texto Único Ordenado de la Ley N 1" in seccion_texto
    assert "01/02/2023" in seccion_texto
    assert "5 de enero de 2023" in seccion_texto
    assert "**Apariciones de «Artículo»:** 2" in seccion_texto
    assert "POSIBLE ESCANEADO, no sirve" not in seccion_texto

    assert "**Texto extraíble:** 0.0 caracteres por página" in seccion_escaneado
    assert "POSIBLE ESCANEADO, no sirve" in seccion_escaneado
    assert "**Error:**" in seccion_roto

    for seccion in (seccion_texto, seccion_escaneado, seccion_roto):
        assert re.search(
            r"url_oficial:\s*\nfecha_de_la_version:\s*\nnivel_sugerido:\s*$",
            seccion.strip(),
        )
