"""Tests para chunking por artículos (T4.8c)."""

from app.rag.ingest import chunks_por_articulos, fragmentar


class TestChunkingArticulos:
    """Pruebas del chunking por artículos con textos sintéticos."""

    def test_articulo_con_punto_guion(self):
        """Encabezado válido: 'Artículo 44.- TÍTULO'."""
        texto = (
            "Preámbulo del documento.\n\n"
            "Artículo 44.- CÓMPUTO DE LOS PLAZOS\n"
            "El término prescriptorio se computará desde el 1 de enero.\n\n"
            "Artículo 45.- INTERRUPCIÓN\n"
            "El plazo se interrumpe por notificación."
        )
        chunks = chunks_por_articulos(texto, "CT")

        refs = [c.referencia for c in chunks]
        # Incluye preámbulo + 2 artículos
        assert refs == ["Preámbulo", "CT Art. 44", "CT Art. 45"]
        # Verificar que el chunk del artículo 44 empieza con el encabezado
        art44 = next(c for c in chunks if c.referencia == "CT Art. 44")
        assert art44.texto.startswith("Artículo 44.- CÓMPUTO")
        # El chunk del artículo 44 NO debe contener el encabezado del 45
        assert "Artículo 45" not in art44.texto

    def test_articulo_con_abreviatura(self):
        """Encabezado válido: 'Art. 19.- TÍTULO'."""
        texto = "Art. 19.- COMISIÓN DE FISCALIZACIÓN\nEl contenido del artículo."
        chunks = chunks_por_articulos(texto, "CT")

        assert len(chunks) == 1
        assert chunks[0].referencia == "CT Art. 19"
        assert chunks[0].texto.startswith("Art. 19.- COMISIÓN")

    def test_articulo_con_sufijo_letra(self):
        """Encabezado válido: 'Artículo 126-A.- TÍTULO'."""
        texto = "Artículo 126-A.- PRUEBAS DE OFICIO\nContenido con sufijo."
        chunks = chunks_por_articulos(texto, "CT")

        assert len(chunks) == 1
        assert chunks[0].referencia == "CT Art. 126-A"

    def test_no_coincide_articulo_en_texto(self):
        """'artículo 10 del Reglamento' NO es encabezado (falta .-)."""
        texto = (
            "Artículo 6.- ARTÍCULO VÁLIDO\n"
            "Este artículo menciona el artículo 10 del Reglamento para referencia.\n\n"
            "Artículo 7.- OTRO VÁLIDO\n"
            "Contenido."
        )
        chunks = chunks_por_articulos(texto, "CT")

        refs = [c.referencia for c in chunks]
        assert refs == ["CT Art. 6", "CT Art. 7"]
        # El chunk del artículo 6 NO debe tener referencia "Art. 10"
        for c in chunks:
            assert "Art. 10" not in c.referencia

    def test_no_coincide_para_efecto_del_articulo(self):
        """'Para efecto del artículo 19 del Decreto' NO es encabezado."""
        texto = (
            "Artículo 6.- TÍTULO VÁLIDO\n"
            "Para efecto del artículo 19 del Decreto, se aplica lo siguiente.\n"
            "Contenido del artículo 6."
        )
        chunks = chunks_por_articulos(texto, "CT")

        assert len(chunks) == 1
        assert chunks[0].referencia == "CT Art. 6"
        # El texto debe contener la frase completa
        assert "artículo 19 del Decreto" in chunks[0].texto

    def test_nota_al_pie_antes_de_articulo(self):
        """Nota al pie '(55) Artículo 45.-' SÍ es encabezado."""
        texto = (
            "Artículo 44.- ANTERIOR\n"
            "Contenido.\n\n"
            "(55) Artículo 45.- INTERRUPCIÓN\n"
            "Contenido del 45."
        )
        chunks = chunks_por_articulos(texto, "CT")

        refs = [c.referencia for c in chunks]
        assert "CT Art. 44" in refs
        assert "CT Art. 45" in refs

    def test_sin_encabezados_reales_usa_fragmento_n(self):
        """Si no hay encabezados reales, fragmentar usa referencia 'Fragmento N'."""
        texto = "Este es un texto sin encabezados de artículo válidos.\n\nOtro párrafo."
        chunks = fragmentar(texto, "norma", "CT")

        assert len(chunks) >= 1
        refs = [c.referencia for c in chunks]
        assert any(r.startswith("Fragmento") for r in refs)

    def test_articulo_muy_largo_divide_en_partes(self):
        """Artículo > MAX_FRAGMENTO se divide en partes numeradas."""
        from app.rag.ingest import MAX_FRAGMENTO
        contenido_largo = "Contenido. " * (MAX_FRAGMENTO // 10 + 100)
        texto = f"Artículo 100.- TÍTULO LARGO\n{contenido_largo}"
        chunks = chunks_por_articulos(texto, "CT")

        assert len(chunks) > 1
        refs = [c.referencia for c in chunks]
        # Todas las partes deben tener el mismo número de artículo
        assert all("Art. 100" in r for r in refs)
        assert any("(parte" in r for r in refs)

    def test_advertencia_si_mas_de_15_partes(self, caplog):
        """Si un artículo genera >15 partes, se reporta advertencia."""
        import logging
        from app.rag.ingest import MAX_FRAGMENTO
        # Generar contenido para >15 partes
        contenido_largo = "X " * (MAX_FRAGMENTO * 20)
        texto = f"Artículo 200.- MUY LARGO\n{contenido_largo}"

        with caplog.at_level(logging.WARNING):
            chunks = chunks_por_articulos(texto, "CT")

        # Verificar que hay advertencia en logs
        assert any("partes (>15)" in m.message for m in caplog.records)