#!/usr/bin/env python3
"""Auditoría de chunks ingestados (solo lectura, simulación en memoria).

Para cada fuente ya ingestada:
- Imprime la secuencia de artículos detectados
- Detecta saltos o repeticiones raras (ej: 44, 45, 44)
- Artículos con más de 15 partes
- 15 fragmentos al azar verificando que si la referencia dice "Art. N",
  el encabezado "Artículo N" aparezca en los primeros 120 chars de la primera parte
"""

import asyncio
import hashlib
import random
import re
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

from app.core.config import settings, REPO_ROOT
from app.rag.ingest import (
    MAX_FRAGMENTO,
    SOLAPAMIENTO,
    ARTICULO_RE,
    _ventanas,
    extraer_texto,
    cargar_metadata,
    fragmentar,
)

# Simular el chunker NUEVO (mismo código que ingestar_corpus usa)
def fragmentar_nuevo(texto: str, tipo: str, sigla: str | None = None):
    """Usa el fragmentar actual (ya actualizado)."""
    from app.rag.ingest import fragmentar
    return fragmentar(texto, tipo, sigla)


async def auditar_fuente(conn, fuente_id, titulo, sigla, tipo, archivo_path):
    """Audita una fuente comparando chunks actuales vs chunker nuevo."""
    print(f"\n{'='*80}")
    print(f"FUENTE: {titulo}")
    print(f"  Sigla: {sigla}, Tipo: {tipo}")
    print(f"{'='*80}")

    # 1. Obtener chunks actuales de la BD
    chunks_bd = (
        await conn.execute(
            text(
                "SELECT ordinal, referencia, texto, nivel FROM fuente_chunk "
                "WHERE fuente_id = :fid ORDER BY ordinal"
            ),
            {"fid": fuente_id},
        )
    ).mappings().all()

    if not chunks_bd:
        print("  (sin chunks en BD)")
        return

    # 2. Extraer secuencia de artículos de BD
    secuencia_bd = []
    for c in chunks_bd:
        ref = c["referencia"]
        m = re.match(r".*?Art\.?\s+(\d+[A-Za-z]?)", ref, re.I)
        if m:
            secuencia_bd.append(m.group(1))

    print(f"\n  Secuencia de artículos (BD, {len(secuencia_bd)} refs):")
    print(f"  {secuencia_bd[:50]}{'...' if len(secuencia_bd) > 50 else ''}")

    # Detectar saltos/repeticiones raras
    for i in range(1, len(secuencia_bd)):
        if secuencia_bd[i] == secuencia_bd[i-1]:
            # Repetición del mismo número (puede ser partes)
            pass
        else:
            # Verificar salto numérico
            try:
                num_ant = int(re.sub(r"[A-Za-z]", "", secuencia_bd[i-1]))
                num_act = int(re.sub(r"[A-Za-z]", "", secuencia_bd[i]))
                if abs(num_act - num_ant) > 5:
                    print(f"  ⚠ SALTO RARO: {secuencia_bd[i-1]} -> {secuencia_bd[i]}")
            except ValueError:
                pass

    # 3. Artículos con más de 15 partes (en BD)
    from collections import Counter
    refs_bd = [c["referencia"] for c in chunks_bd]
    count_refs = Counter(refs_bd)
    print(f"\n  Artículos con más de 15 partes (BD):")
    for ref, cnt in count_refs.items():
        if cnt > 15:
            print(f"    {ref}: {cnt} partes")

    # 4. Simular chunker NUEVO en memoria
    print(f"\n  --- Simulación chunker NUEVO ---")
    try:
        # Cargar metadata sin verificar (para auditoría)
        import yaml
        texto_meta = archivo_path.with_suffix(".meta.yaml").read_text(encoding="utf-8")
        meta = yaml.safe_load(texto_meta)
        contenido = extraer_texto(archivo_path)
        chunks_nuevos = fragmentar_nuevo(contenido, meta["tipo"], meta.get("sigla"))
    except Exception as e:
        print(f"  Error en simulación: {e}")
        chunks_nuevos = []

    # Secuencia de artículos del chunker nuevo
    secuencia_nueva = []
    for c in chunks_nuevos:
        m = re.match(r".*?Art\.?\s+(\d+[A-Za-z]?)", c.referencia, re.I)
        if m:
            secuencia_nueva.append(m.group(1))

    print(f"  Secuencia nueva ({len(secuencia_nueva)} refs):")
    print(f"  {secuencia_nueva[:50]}{'...' if len(secuencia_nueva) > 50 else ''}")

    # 5. Comparar referencias
    refs_bd_set = set(refs_bd)
    refs_nuevas_set = {c.referencia for c in chunks_nuevos}
    solo_en_bd = refs_bd_set - refs_nuevas_set
    solo_en_nuevas = refs_nuevas_set - refs_bd_set
    en_ambos = refs_bd_set & refs_nuevas_set

    print(f"\n  Cambios de referencias:")
    print(f"    Solo en BD: {len(solo_en_bd)}")
    print(f"    Solo en nuevas: {len(solo_en_nuevas)}")
    print(f"    En ambas: {len(en_ambos)}")

    if solo_en_bd:
        print(f"    Ejemplos solo BD: {sorted(solo_en_bd)[:5]}")
    if solo_en_nuevas:
        print(f"    Ejemplos solo nuevas: {sorted(solo_en_nuevas)[:5]}")

    # 6. Verificar 15 fragmentos al azar
    print(f"\n  Verificación aleatoria (15 chunks):")
    indices = random.sample(range(len(chunks_bd)), min(15, len(chunks_bd)))
    for idx in indices:
        c = chunks_bd[idx]
        ref = c["referencia"]
        texto = c["texto"]
        m = re.match(r".*?Art\.?\s+(\d+[A-Za-z]?)", ref, re.I)
        if not m:
            continue
        art_num = m.group(1)
        # Buscar "Artículo N" o "Art. N" en primeros 120 chars
        patron = rf"Art[ií]culo\s+{re.escape(art_num)}"
        match = re.search(patron, texto[:120], re.I)
        estado = "OK" if match else "FAIL"
        preview = texto[:150].replace("\n", " ").encode("ascii", "replace").decode("ascii")
        print(f"    {estado} Ord:{c['ordinal']} Ref:{ref} | {preview}...")

    # Resumen
    return {
        "fuente": titulo,
        "chunks_bd": len(chunks_bd),
        "chunks_nuevos": len(chunks_nuevos),
        "refs_solo_bd": len(solo_en_bd),
        "refs_solo_nuevas": len(solo_en_nuevas),
    }


async def main():
    engine = create_async_engine(settings.database_url_owner)
    async with engine.connect() as conn:
        # Obtener fuentes oficiales (es_prueba = false)
        fuentes = (
            await conn.execute(
                text(
                    "SELECT id, titulo, sigla, tipo FROM fuente_normativa "
                    "WHERE es_prueba = false ORDER BY titulo"
                )
            )
        ).mappings().all()

        print(f"Auditoría de {len(fuentes)} fuentes oficiales")
        print("="*80)

        resultados = []
        for f in fuentes:
            # Buscar archivo PDF
            from pathlib import Path
            base_dir = REPO_ROOT / "corpus" / "oficial"
            # Buscar por nombre de archivo que coincida
            pdfs = list(base_dir.glob("*.pdf"))
            archivo = None
            for pdf in pdfs:
                # Comparar sha256
                sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
                sha_bd = (
                    await conn.execute(
                        text("SELECT sha256 FROM fuente_normativa WHERE id = :id"),
                        {"id": f["id"]},
                    )
                ).scalar()
                if sha == sha_bd:
                    archivo = pdf
                    break

            if archivo:
                res = await auditar_fuente(conn, f["id"], f["titulo"], f["sigla"], f["tipo"], archivo)
                if res:
                    resultados.append(res)

        # Resumen global
        print(f"\n{'='*80}")
        print("RESUMEN GLOBAL")
        print(f"{'='*80}")
        for r in resultados:
            print(f"{r['fuente'][:60]:60s} | BD:{r['chunks_bd']:4d} | Nuevo:{r['chunks_nuevos']:4d} | Solo BD:{r['refs_solo_bd']:3d} | Solo Nuevo:{r['refs_solo_nuevas']:3d}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())