# Corpus normativo

Cada documento `.txt`, `.md` o `.pdf` necesita un archivo de metadatos con el
mismo nombre base: `documento.txt` usa `documento.meta.yaml`. También se admite
`documento.txt.meta.yaml`. `LEEME.md` es solo esta guía y no se ingesta.

**No se adivinan metadatos.** Sin archivo YAML, sin los campos obligatorios o sin
`verificado: true`, el documento se omite y se informa el motivo. Son obligatorios
`nivel`, `tipo`, `titulo`, `es_prueba` y `verificado`; el resto es opcional. Una
fuente queda localizada por el propio documento del corpus, por `url_oficial` o
por `archivo`. La verificación debe hacerla una persona contra la fuente oficial y
confirmarla por escrito; solo entonces un script (`confirmar_corpus.py` o
`importar_fuentes.py --confirmar-lote`) pone `verificado: true`. El agente nunca lo
pone. Los documentos de `corpus/prueba/` son ficticios: allí `verificado: true` solo
certifica que sus metadatos de prueba son coherentes, no que tengan validez legal.

## Plantilla comentada

```yaml
# Nivel de autoridad, de 1 (mayor) a 5 (no citable). Obligatorio.
nivel: 1
# Uno de: norma, informe_sunat, oficio, rtf_observancia, rtf, casacion, boletin.
# Obligatorio.
tipo: norma
# Título literal revisado por una persona. Obligatorio.
titulo: ""
# Opcionales: identificador, emisor y sigla de la fuente. No se inventan.
numero: ""
emisor: ""
# Opcional; se antepone a las referencias de artículos.
sigla: ""
# Fechas opcionales en formato AAAA-MM-DD. Vacío = vigente sin fecha comprobada.
fecha_publicacion:
vigente_desde:
# Opcional. Déjalo vacío si no tiene fin de vigencia comprobado.
vigente_hasta:
# Opcional si el PDF está en el corpus. Si existe, debe ser una URL http(s).
url_oficial: ""
# Opcional; ruta relativa al corpus para un documento local sin URL.
archivo: ""
# Opcionales; el mismo tema y posturas distintas permiten detectar conflicto.
tema: ""
postura: ""
# true únicamente para documentos ficticios claramente marcados como prueba.
# Obligatorio.
es_prueba: false
# La ingesta exige exactamente true tras la revisión humana. Obligatorio.
# Solo scripts/confirmar_corpus.py o scripts/importar_fuentes.py --confirmar-lote
# pueden poner verificado: true, tras una respuesta humana escrita.
verificado: false
```

Para crear una plantilla sin verificar junto a un documento:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\plantilla_meta.py corpus\documento.txt
```

Para crear fichas provisionales de los PDF locales que aún no tienen metadatos:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\importar_fuentes.py --registrar-locales --corpus corpus\oficial
```

Solo usa el nombre del archivo como título provisional; deja `nivel`, `tipo` y
los demás datos en `PENDIENTE` o vacíos para que una persona los complete. No
verifica nada ni pone `verificado: true`.

## Significado de los niveles

1. **Norma vigente:** máxima autoridad dentro del corpus.
2. **Informes y oficios:** interpretaciones administrativas.
3. **RTF de observancia obligatoria:** precedente administrativo de ese nivel.
4. **Otras RTF y casaciones:** antecedentes de autoridad inferior para este pipeline.
5. **Boletines y opiniones:** se almacenan para consulta interna, pero nunca se
   recuperan como evidencia ni se citan en una respuesta.

La vigencia se controla con `vigente_desde` y `vigente_hasta`. Los PDF deben
contener texto extraíble; un PDF escaneado se rechaza y no se aplica OCR.

## Ingesta (local)

```powershell
cd backend
.venv\Scripts\python.exe scripts\ingestar_corpus.py --ruta ..\corpus
```

El script usa el rol dueño, calcula el SHA-256 de cada archivo y evita duplicados.
Los embeddings los genera el proveedor configurado en `.env`; los modelos no se
escriben en el código.

## Ingesta a Neon (demo cloud, desde tu PC)

Usa Ollama local para generar embeddings y escribe en Neon (rol dueño). **No guarda la URL en disco**.

```bat
backend\scripts\ingestar_neon.bat
```

- Requiere Ollama con `nomic-embed-text` (embeddings 768 dims, mismos en ingesta y consulta).
- Pide `DATABASE_URL_OWNER` de Neon sin eco.
- Muestra `alembic current` y conteos finales (`fuente_normativa`, `fuente_chunk`).
- Ejecuta `ingestar_corpus.py --ruta ..\corpus\oficial --reiniciar-oficial` (pide confirmación `SI`).
- No lo ejecutes contra Neon sin revisar la URL/entorno.
