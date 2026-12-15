# Avance del Proyecto — Tax con Fe (chullpi)

Registro para el gerente. Basado en **commits reales** (git log). Agrupado por tema con commit y archivos principales. Lo que **NO está construido** se marca explícitamente al final.

---

## ✅ Implementado y funcionando (commits reales)

### 1. Despliegue en la nube (Modal + Neon + Vercel + Auth0)
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `88018ac` | T6.2 fase 5 | `docs/DESPLIEGUE.md`, `.env.modal.example`, `modal_app.py` |
| `863d631` | T6.2 fase 1 | Limpieza y ajustes previos |
| `3126084` | T6.2 fase 2 | `backend/scripts/ingestar_neon.bat`, `_ingestar_neon_helper.py` |
| `0915883` | T6.2 fase 3 | RAG web/UI y calentamiento |
| `d007b58` | Docs | `backend/scripts/subir_todo.bat`, dos remotes |

**Qué funciona:** API en Modal (CPU scale-to-zero), clase `Llm` GPU T4 (scale-to-zero, solo `.remote()`), BD en Neon con pgvector, frontend en Vercel (redeploy automático en push a `master`), Auth0 para login.

### 2. Asistente con citas (RAG completo)
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `f8eecb5` | Docs | `README.md`, `docs/MAPA_DEL_PROYECTO.md` |
| `657bcc7` | Problema 2.4 | `backend/app/core/config.py`, `modal_app.py`, `.env.example`, `.env.modal.example`, `docs/DISENO.md`, `docs/DESPLIEGUE.md` |
| `ff0115c` | Problema 2.2 y 2.3 | `backend/app/rag/service.py`, `backend/app/rag/providers/base.py`, `backend/app/rag/providers/ollama.py`, `backend/app/rag/providers/modal.py`, `backend/app/tests/test_rag_contexto.py` |
| `e91fde5` | RAG | Web cuando LLM se abstiene |
| `d939614` | RAG | Calentamiento en Modal y modelo instruct |

**Qué funciona:**
- Recuperación híbrida (vectorial pgvector + léxica pg_trgm) en `fuente_chunk`
- Generación con LLM (Ollama local / Modal GPU) + validación estricta de citas
- Modo extractivo como fallback si validación falla
- Presupuesto de tokens (caracteres/3.5, recorta al 75% de `LLM_NUM_CTX`)
- Reintento 1 vez con la mitad de fragmentos ante error 400 "exceeds context size"
- `LLM_NUM_CTX = 8192` (warmup y chat usan el mismo valor, evita recarga de modelo)

### 3. Corpus cargado y ingesta
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `3126084` | T6.2 fase 2 | `backend/scripts/ingestar_neon.bat` |
| `befaf61` | T6.2 fase 5 | Documentación de demo |

**Qué funciona:**
- Script `ingestar_neon.bat` usa Ollama local (`nomic-embed-text` 768 dims) para embeddings
- Ingesta idempotente por `sha256` y `hash_inputs`
- Metadatos con `verificado: true` **solo** tras confirmación humana (`confirmar_corpus.py`)
- Chunking por artículo (Código Tributario) o por tamaño/solapamiento

### 4. Enlaces y cronogramas SUNAT (resolución directa sin LLM)
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `649953a` | Problema 1 | `backend/app/rag/web.py`, `backend/app/rag/service.py`, `backend/app/tests/test_rag_secciones_cronograma.py` |
| `7d578ba` | F2 | `backend/app/rag/cronograma.py`, `backend/app/rag/discover.py`, `backend/app/rag/web.py` |

**Qué funciona:**
- `resolver_directo_web()` resuelve enlaces oficiales y cronogramas **antes** de crear proveedores/embeddings
- Atajos de enlaces oficiales sembrados (tabla en BD)
- Parseo de tablas de vencimientos SUNAT (HTML/TXT) → "este mes" = período anterior
- Selección correcta de tabla (mensual vs atraso de registros electrónicos)
- Si no hay coincidencia clara → abstención `ENLACE_NO_ENCONTRADO` sin llamar al LLM

### 5. Normalización de errores de escritura (4 capas)
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `9bbad50` | F3 | `backend/app/rag/normalizador.py`, `backend/app/tests/test_rag_normalizador.py` |

**Qué funciona (4 capas, determinista, sin IA):**
1. **Minúsculas + sin tildes** para comparar
2. **Separar palabras pegadas** con vocabulario tributario frecuente ("stribytps" → "strip y tips")
3. **Diccionario aprobado** (sinónimos/typos: "lwy" → "ley", "lonk" → "link", "delarscion" → "declaración")
4. **Similitud alta** (umbral 0.86) — solo sugiere si confianza alta
- Banner "Entendí tu consulta como…" **solo** si el texto cambió o confianza baja; en silencio si no hay cambio

### 6. Marcadores clicables en UI
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `9bbad50` | F3 | `frontend/src/lib/marcadores.ts`, `frontend/src/app/empresas/[id]/asistente/page.tsx` |

**Qué funciona:**
- Respuestas con citas `[F1]`, `[F2]`... numeradas por orden en prompt
- Click en `[F1]` abre panel lateral con fragmento completo y fuente
- Etiqueta "Fuente web · no verificada" para fragmentos web

### 7. Limpieza de contexto web (sin menús ni navegación)
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `110ebd5` | Problema 2.1 y 2.6 | `backend/app/rag/limpieza.py`, `backend/app/rag/web.py`, `backend/app/rag/service.py`, `backend/app/tests/test_rag_limpieza.py` |

**Qué funciona (determinista, sin IA):**
- Elimina menús, cabeceras, pies, bloques con alta densidad de enlaces de páginas web
- Descarta fragmentos que sean **mayormente menú** (no entran al prompt)
- Limpia boilerplate de corpus antiguo en consulta: "Pasar al contenido principal", "Menu top", "Cronograma × Cerrar Cronograma..."
- No reingesta nada; se aplica en tiempo de consulta

### 8. Documentación
| Commit | Fecha | Archivos principales |
|--------|-------|---------------------|
| `f8eecb5` | Docs | `README.md`, `docs/MAPA_DEL_PROYECTO.md` |
| `657bcc7` | Problema 2.4 | `docs/DISENO.md`, `docs/DESPLIEGUE.md` |
| `2f8701b` | Docs | `docs/DISENO.md`, `docs/TAREAS.md` |
| `d007b58` | Docs | `backend/scripts/subir_todo.bat` |

**Qué existe:**
- `README.md`: visión general, arquitectura, instalación, variables, despliegue, costos, troubleshooting
- `docs/DISENO.md`: diseño técnico completo (arquitectura, BD, pipeline RAG, plan 7 días)
- `docs/TAREAS.md`: lista de tareas por día/fase con aceptaciones
- `docs/DESPLIEGUE.md`: guía paso a paso demo cloud
- `docs/MAPA_DEL_PROYECTO.md`: mapa de carpetas/archivos, diagrama de flujo de pregunta, 6 archivos clave para mostrar a no técnicos
- `AGENTS.md`: reglas obligatorias para agentes (Nivel 1 sin IA, RLS, auditoría, etc.)

---

## ❌ Diseñado, aún NO construido

> **Regla:** No se marca como hecho nada que no esté en el código. El diseño está en `docs/DISENO.md` §9 y `docs/TAREAS.md` sección "Roles y entrenamiento supervisado".

| Funcionalidad | Estado | Dónde está su diseño |
|---------------|--------|---------------------|
| **Botones Guardar / Cargar / Borrar / Corregir** | NO construido | `DISENO.md` §9.1 (semántica provisional v0, pendiente confirmación gerente) |
| **Roles supervisor / especialista / entrenador** | NO construido | `DISENO.md` §9.2, `TAREAS.md` "Roles y entrenamiento supervisado" |
| **Panel del supervisor** (actividad especialistas, aprobar/rechazar) | NO construido | `DISENO.md` §9.3, `TAREAS.md` fase B |
| **Subida de archivos por especialista** (cuarentena, antivirus, límite 100 MB / 1 GB) | NO construido | `DISENO.md` §9.4, `TAREAS.md` fase C (requiere Redis + worker + almacenamiento externo) |
| **Documento propio** (privado, `owner_id + upload_id`, RLS, "no oficial", caduca) | NO construido | `DISENO.md` §9.6, `TAREAS.md` fase C |
| **Enrutador de fuentes con archivo propio** (propio → web oficial → corpus) | NO construido | `DISENO.md` §9.7, `TAREAS.md` fase C |
| **Caso Excel** (pandas determinista, LLM solo redacta, cronograma SUNAT con cita web "no verificada") | NO construido | `DISENO.md` §9.8, `TAREAS.md` fase C (capa de app separada, `engine`/`ingestion` sin IA) |
| **Aprendizaje por estructura** (ejemplos aprobados aportan solo estilo/estructura, nunca datos) | NO construido | `DISENO.md` §9.1 (futuro, fases B/C) |
| **Cargas y cruces en la nube** | NO en demo | Requieren Redis + worker ARQ + almacenamiento externo (`TAREAS.md` Pendientes) |

---

## Resumen de commits recientes (últimos 8)

```
f8eecb5 docs: README.md y MAPA_DEL_PROYECTO.md completos
657bcc7 Problema 2.4: num_ctx 8192 en config, modal_app.py warmup/chat y docs
ff0115c Problema 2.2 y 2.3: orden del contexto y presupuesto de tokens
110ebd5 Problema 2.1 y 2.6: limpiar navegacion y ocultar entendimiento redundante
649953a Problema 1: resolver enlaces y cronogramas sin GPU
9bbad50 F3: normalizacion de consultas y marcadores F#
7d578ba F2: secciones oficiales, enlaces y cronograma vigente sin LLM
2f8701b Docs: ajustes de diseno (estructura, archivo propio, investigacion Modal, Excel, enlaces, normalizacion)
```

---

*Última actualización: basado en `git log --oneline` al 14/12/2026. Este documento se regenera manualmente al cerrar hitos.*