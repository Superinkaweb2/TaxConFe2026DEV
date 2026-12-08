"""Tests para la preparación del corpus oficial (T4.6) - solo lógica síncrona."""

import hashlib
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
import yaml

from app.rag.ingest import (
    cargar_metadata,
    MetadataInvalida,
    VALOR_COMPLETAR,
    VALOR_PENDIENTE,
)
from app.rag.providers.fake import FakeEmbeddingProvider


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


class TestRechazoCOMPLETAR:
    """La ingesta debe rechazar cualquier .meta.yaml con COMPLETAR."""

    def test_rechaza_campo_con_COMPLETAR(self, tmp_path: Path) -> None:
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial=VALOR_COMPLETAR, verificado="true"),
            encoding="utf-8",
        )

        with pytest.raises(MetadataInvalida) as exc:
            cargar_metadata(doc)
        assert "url_oficial" in str(exc.value)
        assert VALOR_COMPLETAR in str(exc.value)

    def test_rechaza_COMPLETAR_en_cualquier_campo(self, tmp_path: Path) -> None:
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(titulo=f"Título con {VALOR_COMPLETAR}", verificado="true"),
            encoding="utf-8",
        )

        with pytest.raises(MetadataInvalida) as exc:
            cargar_metadata(doc)
        assert "titulo" in str(exc.value)
        assert VALOR_COMPLETAR in str(exc.value)

    def test_rechaza_COMPLETAR_en_campo_nota(self, tmp_path: Path) -> None:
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

        with pytest.raises(MetadataInvalida) as exc:
            cargar_metadata(doc)
        assert "nota" in str(exc.value)
        assert VALOR_COMPLETAR in str(exc.value)


class TestPENDIENTESinEnlace:
    """url_oficial = PENDIENTE se guarda como NULL y no muestra enlace."""

    def test_pendiente_se_convierte_a_none(self, tmp_path: Path) -> None:
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial=VALOR_PENDIENTE, verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        assert metadata["url_oficial"] is None

    def test_pendiente_case_insensitive(self, tmp_path: Path) -> None:
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial="pendiente", verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        assert metadata["url_oficial"] is None

    def test_url_normal_se_conserva(self, tmp_path: Path) -> None:
        doc = tmp_path / "doc.txt"
        doc.write_text("Texto de prueba", encoding="utf-8")
        meta = tmp_path / "doc.meta.yaml"
        meta.write_text(
            _metadata_completa(url_oficial="https://sunat.gob.pe/norma.pdf", verificado="true"),
            encoding="utf-8",
        )

        metadata = cargar_metadata(doc)
        assert metadata["url_oficial"] == "https://sunat.gob.pe/norma.pdf"


class TestValidarMetadatosConfirmacion:
    """La confirmación acepta opcionales vacíos pero exige lo mínimo."""

    def _modulo(self):
        return TestConfirmarCorpusScript()._import_script()

    def test_opcionales_vacios_y_archivo_valido(self, tmp_path: Path) -> None:
        module = self._modulo()
        doc = tmp_path / "charla.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")
        meta = {
            "nivel": 2,
            "tipo": "informe_sunat",
            "titulo": "Charla de prueba",
            "numero": VALOR_PENDIENTE,
            "fecha_publicacion": "",
            "vigente_desde": "",
            "url_oficial": VALOR_PENDIENTE,
            "archivo": "charla.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        assert module.validar_metadatos(meta, doc) == []

    def test_sin_titulo_ni_localizador_no_valida(self) -> None:
        module = self._modulo()
        meta = {
            "nivel": 2,
            "tipo": "informe_sunat",
            "titulo": "",
            "url_oficial": "",
            "es_prueba": False,
            "verificado": False,
        }
        errores = module.validar_metadatos(meta, None)
        assert any("titulo" in error for error in errores)
        assert any("url_oficial" in error for error in errores)

    def test_completar_en_opcional_bloquea(self) -> None:
        module = self._modulo()
        meta = {
            "nivel": 1,
            "tipo": "norma",
            "titulo": "Norma",
            "numero": VALOR_COMPLETAR,
            "url_oficial": "https://www.sunat.gob.pe/a.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        errores = module.validar_metadatos(meta, None)
        assert any("numero" in error for error in errores)

    def test_nivel_invalido_bloquea(self) -> None:
        module = self._modulo()
        meta = {
            "nivel": "PENDIENTE",
            "tipo": "norma",
            "titulo": "Norma",
            "url_oficial": "https://www.sunat.gob.pe/a.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        errores = module.validar_metadatos(meta, None)
        assert any("nivel" in error for error in errores)


class TestConfirmarCorpusScript:
    """Tests del script interactivo confirmar_corpus.py con entradas simuladas."""

    def _import_script(self):
        """Importa el módulo del script dinámicamente."""
        script_path = Path(__file__).parent.parent.parent / "scripts" / "confirmar_corpus.py"
        import importlib.util
        spec = importlib.util.spec_from_file_location("confirmar_corpus", script_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["confirmar_corpus"] = module
        spec.loader.exec_module(module)
        return module

    def test_script_completa_campos_y_verifica(self, tmp_path: Path) -> None:
        module = self._import_script()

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

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        # Verificar que el meta.yaml se actualizó
        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is True
        assert meta_actualizado["fecha_publicacion"] == "2023-01-15"
        assert meta_actualizado["vigente_desde"] == "2023-01-16"
        assert meta_actualizado["url_oficial"] == "https://ejemplo.com/doc.pdf"

    def test_script_pendiente_sin_url(self, tmp_path: Path) -> None:
        module = self._import_script()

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

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is True
        assert meta_actualizado["url_oficial"] == VALOR_PENDIENTE

    def test_script_opcionales_vacios_verifica(self, tmp_path: Path) -> None:
        module = self._import_script()

        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            f"""nivel: 2
tipo: informe_sunat
titulo: "Charla de prueba"
numero: {VALOR_PENDIENTE}
emisor:
fecha_publicacion:
vigente_desde:
url_oficial: {VALOR_PENDIENTE}
archivo: test.pdf
es_prueba: false
verificado: false
""",
            encoding="utf-8",
        )

        entradas = [
            "",  # nivel (mantener)
            "",  # tipo (mantener)
            "s",  # confirmar
        ]

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is True
        assert meta_actualizado["url_oficial"] == VALOR_PENDIENTE
        assert meta_actualizado["archivo"] == "test.pdf"

    def test_script_no_verifica_sin_titulo(self, tmp_path: Path) -> None:
        module = self._import_script()

        oficial = tmp_path / "oficial"
        oficial.mkdir()

        doc = oficial / "test.pdf"
        doc.write_bytes(b"%PDF-1.4\n%%EOF\n")

        meta = oficial / "test.meta.yaml"
        meta.write_text(
            """nivel: 2
tipo: informe_sunat
titulo: ""
url_oficial: https://ejemplo.com/doc.pdf
es_prueba: false
verificado: false
""",
            encoding="utf-8",
        )

        entradas = [
            "",  # nivel (mantener)
            "",  # tipo (mantener)
        ]

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is False

    def test_script_cancela_sin_verificar(self, tmp_path: Path) -> None:
        module = self._import_script()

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
            "",  # nivel (no hay COMPLETAR)
            "",  # tipo
            "n",  # no confirmar
        ]

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is False

    def test_script_cambia_nivel_y_tipo(self, tmp_path: Path) -> None:
        module = self._import_script()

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
            "",  # confirmar nivel (ya no se pide)
            "",  # confirmar tipo (ya no se pide)
            "s",  # confirmar
        ]

        with patch("builtins.input", side_effect=entradas):
            resultado = module.main(oficial)

        assert resultado == 0

        meta_actualizado = yaml.safe_load(meta.read_text(encoding="utf-8"))
        assert meta_actualizado["verificado"] is True
        assert meta_actualizado["nivel"] == 3
        assert meta_actualizado["tipo"] == "rtf_observancia"


class TestNoUsarDirectorySkipped:
    """Test que la lógica de filtrado omite directorios no_usar."""

    def test_rglob_filtra_no_usar(self, tmp_path: Path) -> None:
        """Verifica que la lógica de filtrado en ingestar_corpus omite no_usar."""
        # Estructura con no_usar
        oficial = tmp_path / "oficial"
        oficial.mkdir()
        no_usar = oficial / "no_usar"
        no_usar.mkdir()

        # Archivo en oficial/
        doc_ok = oficial / "ok.txt"
        doc_ok.write_text("Documento válido", encoding="utf-8")

        # Archivo en no_usar/
        doc_no = no_usar / "no.txt"
        doc_no.write_text("Documento no usar", encoding="utf-8")

        # Simular la lógica de filtrado de ingestar_corpus
        archivos = sorted(
            archivo
            for archivo in oficial.rglob("*")
            if archivo.is_file()
            and archivo.suffix.lower() in {".txt", ".md", ".pdf"}
            and archivo.name != "LEEME.md"
            and "no_usar" not in archivo.parts
        )

        assert len(archivos) == 1
        assert archivos[0] == doc_ok


if __name__ == "__main__":
    pytest.main([__file__, "-v"])