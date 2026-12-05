#!/usr/bin/env python3
"""Tests standalone para T4.6 - se ejecutan sin pytest ni base de datos."""

import sys
import tempfile
from pathlib import Path

# Añadir el directorio backend al path
sys.path.insert(0, str(Path(__file__).parent.parent))

import yaml

from app.rag.ingest import (
    cargar_metadata,
    MetadataInvalida,
    VALOR_COMPLETAR,
    VALOR_PENDIENTE,
)


def _metadata_completa(
    nivel: int = 1,
    tipo: str = "norma",
    url_oficial: str = "https://example.com",
    verificado: str = "true",
    **extras,
) -> str:
    base = f"""nivel: {nivel}
tipo: {tipo}
titulo: "[PRUEBA] Documento ficticio"
numero: "PRUEBA-001"
emisor: "Emisor ficticio"
sigla: "PRU"
fecha_publicacion: 2026-01-01
vigente_desde: 2026-01-01
url_oficial: "{url_oficial}"
es_prueba: true
verificado: {verificado}
"""
    for k, v in extras.items():
        base += f"{k}: {v}\n"
    return base


def test_rechazo_completar():
    """La ingesta debe rechazar cualquier .meta.yaml con COMPLETAR."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial=VALOR_COMPLETAR, verificado="true"),
            encoding="utf-8",
        )

        try:
            cargar_metadata(doc)
            print("FAIL test_rechazo_completar: Debería haber lanzado MetadataInvalida")
            return False
        except MetadataInvalida as exc:
            if "url_oficial" in str(exc) and VALOR_COMPLETAR in str(exc):
                print("OK test_rechazo_completar: PASA")
                return True
            else:
                print(f"FAIL test_rechazo_completar: Mensaje inesperado: {exc}")
                return False


def test_rechazo_completar_en_cualquier_campo():
    """COMPLETAR en cualquier campo debe ser rechazado."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(titulo=f"Titulo con {VALOR_COMPLETAR}", verificado="true"),
            encoding="utf-8",
        )

        try:
            cargar_metadata(doc)
            print("FAIL test_rechazo_completar_en_cualquier_campo: Debería haber lanzado MetadataInvalida")
            return False
        except MetadataInvalida as exc:
            if "titulo" in str(exc) and VALOR_COMPLETAR in str(exc):
                print("OK test_rechazo_completar_en_cualquier_campo: PASA")
                return True
            else:
                print(f"FAIL test_rechazo_completar_en_cualquier_campo: Mensaje inesperado: {exc}")
                return False


def test_rechazo_completar_en_campo_nota():
    """COMPLETAR en campo nota (extra) debe ser rechazado."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(
                verificado="true",
                nota=f"Esta nota tiene {VALOR_COMPLETAR} adentro",
            ),
            encoding="utf-8",
        )

        try:
            cargar_metadata(doc)
            print("FAIL test_rechazo_completar_en_campo_nota: Debería haber lanzado MetadataInvalida")
            return False
        except MetadataInvalida as exc:
            if "nota" in str(exc) and VALOR_COMPLETAR in str(exc):
                print("OK test_rechazo_completar_en_campo_nota: PASA")
                return True
            else:
                print(f"FAIL test_rechazo_completar_en_campo_nota: Mensaje inesperado: {exc}")
                return False


def test_pendiente_se_convierte_a_none():
    """url_oficial = PENDIENTE se guarda como None."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial=VALOR_PENDIENTE, verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        if metadata["url_oficial"] is None:
            print("OK test_pendiente_se_convierte_a_none: PASA")
            return True
        else:
            print(f"FAIL test_pendiente_se_convierte_a_none: url_oficial = {metadata['url_oficial']}, esperado None")
            return False


def test_pendiente_case_insensitive():
    """url_oficial = pendiente (minusculas) se guarda como None."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial="pendiente", verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        if metadata["url_oficial"] is None:
            print("OK test_pendiente_case_insensitive: PASA")
            return True
        else:
            print(f"FAIL test_pendiente_case_insensitive: url_oficial = {metadata['url_oficial']}, esperado None")
            return False


def test_url_normal_se_conserva():
    """URL normal se conserva tal cual."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial="https://sunat.gob.pe/norma.pdf", verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        if metadata["url_oficial"] == "https://sunat.gob.pe/norma.pdf":
            print("OK test_url_normal_se_conserva: PASA")
            return True
        else:
            print(f"FAIL test_url_normal_se_conserva: url_oficial = {metadata['url_oficial']}")
            return False


def test_script_confirmar_corpus():
    """Test del script interactivo confirmar_corpus.py con entradas simuladas."""
    # Importar el modulo del script dinamicamente
    script_path = Path(__file__).parent.parent.parent / "scripts" / "confirmar_corpus.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("confirmar_corpus", script_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["confirmar_corpus"] = module
    spec.loader.exec_module(module)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            f"""nivel: 1
tipo: norma
titulo: "Documento de prueba"
numero: "TEST-001"
emisor: "Emisor"
sigla: "TEST"
fecha_publicacion: {VALOR_COMPLETAR}
vigente_desde: {VALOR_COMPLETAR}
url_oficial: {VALOR_COMPLETAR}
es_prueba: false
verificado: false
nota: "nota de prueba"
""",
            encoding="utf-8",
        )

        # Simular entradas del usuario
        entradas = [
            "2023-01-15",  # fecha_publicacion
            "2023-01-16",  # vigente_desde
            "https://ejemplo.com/doc.pdf",  # url_oficial
            "",  # nivel (mantener)
            "",  # tipo (mantener)
            "s",  # confirmar
        ]

        from unittest.mock import patch
        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        if resultado != 0:
            print(f"FAIL test_script_confirmar_corpus: script retorno {resultado}")
            return False

        # Verificar que el meta.yaml se actualizo
        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        if (meta_actualizado["verificado"] is True and
            meta_actualizado["fecha_publicacion"] == "2023-01-15" and
            meta_actualizado["vigente_desde"] == "2023-01-16" and
            meta_actualizado["url_oficial"] == "https://ejemplo.com/doc.pdf"):
            print("OK test_script_confirmar_corpus: PASA")
            return True
        else:
            print(f"FAIL test_script_confirmar_corpus: meta actualizado = {meta_actualizado}")
            return False


def test_script_pendiente_sin_url():
    """Test script con PENDIENTE para url_oficial."""
    script_path = Path(__file__).parent.parent.parent / "scripts" / "confirmar_corpus.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("confirmar_corpus", script_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["confirmar_corpus"] = module
    spec.loader.exec_module(module)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            f"""nivel: 2
tipo: informe_sunat
titulo: "Informe de prueba"
numero: "INF-001"
emisor: "SUNAT"
sigla: "INF"
fecha_publicacion: {VALOR_COMPLETAR}
vigente_desde: {VALOR_COMPLETAR}
url_oficial: {VALOR_COMPLETAR}
es_prueba: false
verificado: false
""",
            encoding="utf-8",
        )

        entradas = [
            "2022-03-21",  # fecha_publicacion
            "2022-03-21",  # vigente_desde
            "",  # url_oficial -> Enter para PENDIENTE
            "",  # nivel
            "",  # tipo
            "s",  # confirmar
        ]

        from unittest.mock import patch
        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        if resultado != 0:
            print(f"FAIL test_script_pendiente_sin_url: script retorno {resultado}")
            return False

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        if (meta_actualizado["verificado"] is True and
            meta_actualizado["url_oficial"] == VALOR_PENDIENTE):
            print("OK test_script_pendiente_sin_url: PASA")
            return True
        else:
            print(f"FAIL test_script_pendiente_sin_url: meta actualizado = {meta_actualizado}")
            return False


def test_script_cancela_sin_verificar():
    """Test script cancela (no confirma)."""
    script_path = Path(__file__).parent.parent.parent / "scripts" / "confirmar_corpus.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("confirmar_corpus", script_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["confirmar_corpus"] = module
    spec.loader.exec_module(module)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            f"""nivel: 1
tipo: norma
titulo: "Documento de prueba"
numero: "TEST-001"
emisor: "Emisor"
sigla: "TEST"
fecha_publicacion: 2023-01-01
vigente_desde: 2023-01-01
url_oficial: https://ejemplo.com
es_prueba: false
verificado: false
""",
            encoding="utf-8",
        )

        entradas = [
            "",  # nivel
            "",  # tipo
            "n",  # no confirmar
        ]

        from unittest.mock import patch
        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        if resultado != 0:
            print(f"FAIL test_script_cancela_sin_verificar: script retorno {resultado}")
            return False

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        if meta_actualizado["verificado"] is False:
            print("OK test_script_cancela_sin_verificar: PASA")
            return True
        else:
            print(f"FAIL test_script_cancela_sin_verificar: verificado = {meta_actualizado['verificado']}")
            return False


def test_script_cambia_nivel_y_tipo():
    """Test script cambia nivel y tipo."""
    script_path = Path(__file__).parent.parent.parent / "scripts" / "confirmar_corpus.py"
    import importlib.util
    spec = importlib.util.spec_from_file_location("confirmar_corpus", script_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["confirmar_corpus"] = module
    spec.loader.exec_module(module)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            f"""nivel: 1
tipo: norma
titulo: "Documento de prueba"
numero: "TEST-001"
emisor: "Emisor"
sigla: "TEST"
fecha_publicacion: 2023-01-01
vigente_desde: 2023-01-01
url_oficial: https://ejemplo.com
es_prueba: false
verificado: false
""",
            encoding="utf-8",
        )

        entradas = [
            "3",  # nuevo nivel
            "rtf_observancia",  # nuevo tipo
            "s",  # confirmar
        ]

        from unittest.mock import patch
        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        if resultado != 0:
            print(f"FAIL test_script_cambia_nivel_y_tipo: script retorno {resultado}")
            return False

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        if (meta_actualizado["verificado"] is True and
            meta_actualizado["nivel"] == 3 and
            meta_actualizado["tipo"] == "rtf_observancia"):
            print("OK test_script_cambia_nivel_y_tipo: PASA")
            return True
        else:
            print(f"FAIL test_script_cambia_nivel_y_tipo: meta actualizado = {meta_actualizado}")
            return False


def test_no_usar_directory_skipped():
    """Verifica que la logica de filtrado omite directorios no_usar."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        oficial = tmp_path / "oficial"
        oficial.mkdir()
        no_usar = oficial / "no_usar"
        no_usar.mkdir()

        doc_ok = oficial / "ok.txt"
        doc_ok.write_text("Documento valido", encoding="utf-8")

        doc_no = no_usar / "no.txt"
        doc_no.write_text("Documento no usar", encoding="utf-8")

        # Simular la logica de filtrado de ingestar_corpus
        archivos = sorted(
            archivo
            for archivo in oficial.rglob("*")
            if archivo.is_file()
            and archivo.suffix.lower() in {".txt", ".md", ".pdf"}
            and archivo.name != "LEEME.md"
            and "no_usar" not in archivo.parts
        )

        if len(archivos) == 1 and archivos[0] == doc_ok:
            print("OK test_no_usar_directory_skipped: PASA")
            return True
        else:
            print(f"FAIL test_no_usar_directory_skipped: archivos = {[str(a) for a in archivos]}")
            return False


def main():
    tests = [
        test_rechazo_completar,
        test_rechazo_completar_en_cualquier_campo,
        test_rechazo_completar_en_campo_nota,
        test_pendiente_se_convierte_a_none,
        test_pendiente_case_insensitive,
        test_url_normal_se_conserva,
        test_script_confirmar_corpus,
        test_script_pendiente_sin_url,
        test_script_cancela_sin_verificar,
        test_script_cambia_nivel_y_tipo,
        test_no_usar_directory_skipped,
    ]

    passed = 0
    failed = 0

    for test in tests:
        try:
            if test():
                passed += 1
            else:
                failed += 1
        except Exception as e:
            print(f"FAIL {test.__name__}: EXCEPCION - {e}")
            failed += 1

    print(f"\n{'='*50}")
    print(f"Resultado: {passed} pasaron, {failed} fallaron")
    print(f"{'='*50}")

    return failed == 0


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)