# Corpus normativo

Cada documento `.txt`, `.md` o `.pdf` necesita un archivo de metadatos con el
mismo nombre base: `documento.txt` usa `documento.meta.yaml`. También se admite
`documento.txt.meta.yaml`. `LEEME.md` es solo esta guía y no se ingesta.

**No se adivinan metadatos.** Sin archivo YAML, sin campos obligatorios o sin
`verificado: true`, el documento se omite y se informa el motivo. La verificación
debe hacerla una persona contra la fuente oficial y confirmarla por escrito; solo
entonces un script (`confirmar_corpus.py` o `importar_fuentes.py --confirmar-lote`)
pone `verificado: true`. El agente nunca lo pone. Los documentos de
`corpus/prueba/` son ficticios: allí `verificado: true` solo certifica que sus
metadatos de prueba son coherentes, no que tengan validez legal.

## Plantilla comentada

```yaml
# Nivel de autoridad, de 1 (mayor) a 5 (no citable).
nivel: 1
# Uno de: norma, informe_sunat, oficio, rtf_observancia, rtf, casacion, boletin.
tipo: norma
# Título literal revisado por una persona.
titulo: ""
# Identificador de la fuente; nunca se completa por suposición.
numero: ""
emisor: ""
# Opcional; se antepone a las referencias de artículos.
sigla: ""
# Fechas en formato AAAA-MM-DD.
fecha_publicacion: 2026-01-01
vigente_desde: 2026-01-01
# Opcional. Déjalo vacío si no tiene fin de vigencia comprobado.
vigente_hasta:
url_oficial: "https://..."
# Opcionales; el mismo tema y posturas distintas permiten detectar conflicto.
tema: ""
postura: ""
# true únicamente para documentos ficticios claramente marcados como prueba.
es_prueba: false
# La ingesta exige exactamente true tras la revisión humana.
# Solo scripts/confirmar_corpus.py o scripts/importar_fuentes.py --confirmar-lote
# pueden poner verificado: true, tras una respuesta humana escrita.
verificado: false
```

Para crear una plantilla sin verificar junto a un documento:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\plantilla_meta.py corpus\documento.txt
```

## Significado de los niveles

1. **Norma vigente:** máxima autoridad dentro del corpus.
2. **Informes y oficios:** interpretaciones administrativas.
3. **RTF de observancia obligatoria:** precedente administrativo de ese nivel.
4. **Otras RTF y casaciones:** antecedentes de autoridad inferior para este pipeline.
5. **Boletines y opiniones:** se almacenan para consulta interna, pero nunca se
   recuperan como evidencia ni se citan en una respuesta.

La vigencia se controla con `vigente_desde` y `vigente_hasta`. Los PDF deben
contener texto extraíble; un PDF escaneado se rechaza y no se aplica OCR.

## Ingesta

```powershell
cd backend
.venv\Scripts\python.exe scripts\ingestar_corpus.py --ruta ..\corpus
```

El script usa el rol dueño, calcula el SHA-256 de cada archivo y evita duplicados.
Los embeddings los genera el proveedor configurado en `.env`; los modelos no se
escriben en el código.
