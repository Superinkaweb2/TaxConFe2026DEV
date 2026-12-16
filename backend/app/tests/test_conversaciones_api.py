"""Historial de conversaciones: privacidad, RLS, paginación, borrado lógico y permisos."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.rag import get_rag_providers
from app.core.config import settings
from app.core.db import engine as app_engine
from app.core.db import rag_engine
from app.core.security import hash_password
from app.main import app
from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProviderGuion
from app.rag.service import ProveedoresRAG
from app.tests.rag_fixtures import asegurar_corpus_prueba
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
EMPRESA_B = UUID("00000000-0000-4000-8000-000000000002")
ID_REVISOR = UUID("00000000-0000-4000-8000-000000000103")
ID_CLIENTE = UUID("00000000-0000-4000-8000-000000000104")
PREGUNTA = "¿Cómo se acredita la exhibición imaginaria con una ficha verde de prueba?"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _proveedores(llm: FakeLLMProviderGuion) -> ProveedoresRAG:
    return ProveedoresRAG(llm, FakeEmbeddingProvider())


async def _limpiar_por_modelo(owner, modelo: str) -> None:
    async with owner.begin() as conn:
        conv_ids = (
            await conn.execute(
                text(
                    """
                    SELECT DISTINCT conversacion_id::text
                    FROM consulta_ia
                    WHERE modelo = :modelo AND conversacion_id IS NOT NULL
                    """
                ),
                {"modelo": modelo},
            )
        ).scalars().all()
        consulta_ids = (
            await conn.execute(
                text("SELECT id::text FROM consulta_ia WHERE modelo = :modelo"),
                {"modelo": modelo},
            )
        ).scalars().all()
        if consulta_ids:
            await conn.execute(
                text(
                    """
                    DELETE FROM bitacora
                    WHERE entidad = 'consulta_ia'
                      AND entidad_id = ANY(:ids)
                    """
                ),
                {"ids": list(consulta_ids)},
            )
        if conv_ids:
            await conn.execute(
                text(
                    """
                    DELETE FROM bitacora
                    WHERE entidad = 'conversacion'
                      AND entidad_id = ANY(:ids)
                    """
                ),
                {"ids": list(conv_ids)},
            )
        await conn.execute(
            text("DELETE FROM consulta_ia WHERE modelo = :modelo"),
            {"modelo": modelo},
        )
        if conv_ids:
            await conn.execute(
                text("DELETE FROM conversacion WHERE id = ANY(:ids)"),
                {"ids": list(conv_ids)},
            )


async def _crear_usuario_en_empresa(
    owner, empresa_id: UUID, email: str, rol: str = "cliente"
) -> UUID:
    usuario_id = uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO usuario (
                    id, email, nombre, password_hash, mfa_secret,
                    mfa_activo, es_admin_ff, activo
                ) VALUES (
                    :id, :email, :nombre, :password_hash, NULL,
                    false, false, true
                )
                """
            ),
            {
                "id": usuario_id,
                "email": email,
                "nombre": "Usuario temporal de prueba",
                "password_hash": hash_password(SEED_PASSWORD_DEFAULT),
            },
        )
        await conn.execute(
            text(
                """
                INSERT INTO membresia (usuario_id, empresa_id, rol)
                VALUES (:usuario_id, :empresa_id, CAST(:rol AS rol_enum))
                """
            ),
            {
                "usuario_id": usuario_id,
                "empresa_id": empresa_id,
                "rol": rol,
            },
        )
    return usuario_id


async def _borrar_usuario_temporal(owner, usuario_id: UUID | None) -> None:
    if usuario_id is None:
        return
    async with owner.begin() as conn:
        await conn.execute(
            text("DELETE FROM bitacora WHERE usuario_id = :id"),
            {"id": usuario_id},
        )
        await conn.execute(
            text("DELETE FROM membresia WHERE usuario_id = :id"),
            {"id": usuario_id},
        )
        await conn.execute(
            text("DELETE FROM usuario WHERE id = :id"),
            {"id": usuario_id},
        )


def test_privacidad_entre_usuarios_y_empresas_rls_y_paginacion() -> None:
    async def run() -> None:
        await seed()
        await asegurar_corpus_prueba()
        owner = create_async_engine(settings.database_url_owner)
        modelo = f"fake-conv-{uuid4().hex[:8]}"
        llm = FakeLLMProviderGuion({"": "redactado"}, model=modelo)
        app.dependency_overrides[get_rag_providers] = lambda: _proveedores(llm)
        usuario_b: UUID | None = None
        try:
            await _limpiar_por_modelo(owner, modelo)
            email_b = f"otra-{uuid4().hex[:8]}@example.test"
            usuario_b = await _crear_usuario_en_empresa(
                owner, EMPRESA_B, email_b, rol="cliente"
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                cliente = await _login(client, "cliente@example.test")
                revisor = await _login(client, "revisor@example.test")
                admin = await _login(client, "admin@example.test")
                token_b = await _login(client, email_b)

                # Cliente A: una conversación con dos mensajes.
                primera = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": PREGUNTA},
                    headers=_headers(cliente),
                )
                assert primera.status_code == 200, primera.text
                conv_cliente = primera.json()["conversacion_id"]
                assert conv_cliente
                segunda = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={
                        "pregunta": PREGUNTA + " segunda consulta",
                        "conversacion_id": conv_cliente,
                    },
                    headers=_headers(cliente),
                )
                assert segunda.status_code == 200, segunda.text
                assert segunda.json()["conversacion_id"] == conv_cliente

                # Revisor A: tres conversaciones para probar paginación.
                conv_revisor: list[str] = []
                for indice in range(3):
                    respuesta = await client.post(
                        f"/empresas/{EMPRESA_A}/chat",
                        json={"pregunta": f"{PREGUNTA} variante {indice}"},
                        headers=_headers(revisor),
                    )
                    assert respuesta.status_code == 200, respuesta.text
                    conv_revisor.append(respuesta.json()["conversacion_id"])
                assert len(set(conv_revisor)) == 3

                # Empresa B: conversación propia de un usuario ajeno a A.
                respuesta_b = await client.post(
                    f"/empresas/{EMPRESA_B}/chat",
                    json={"pregunta": PREGUNTA},
                    headers=_headers(token_b),
                )
                assert respuesta_b.status_code == 200, respuesta_b.text
                conv_b = respuesta_b.json()["conversacion_id"]

                # Orden determinista para la paginación del revisor.
                async with owner.begin() as conn:
                    for horas, conv_id in zip((3, 2, 1), conv_revisor):
                        await conn.execute(
                            text(
                                """
                                UPDATE conversacion
                                SET actualizada_en = now()
                                    - make_interval(hours => :horas)
                                WHERE id = :id
                                """
                            ),
                            {
                                "horas": horas,
                                "id": UUID(conv_id),
                            },
                        )

                listado_revisor = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones?limit=2&offset=0",
                    headers=_headers(revisor),
                )
                assert listado_revisor.status_code == 200, listado_revisor.text
                pagina_1 = listado_revisor.json()
                assert pagina_1["total"] == 3
                assert pagina_1["limit"] == 2
                assert pagina_1["offset"] == 0
                assert [item["id"] for item in pagina_1["items"]] == [
                    conv_revisor[2],
                    conv_revisor[1],
                ]
                listado_offset = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones?limit=2&offset=2",
                    headers=_headers(revisor),
                )
                assert listado_offset.status_code == 200, listado_offset.text
                pagina_2 = listado_offset.json()
                assert [item["id"] for item in pagina_2["items"]] == [
                    conv_revisor[0]
                ]
                assert pagina_2["total"] == 3
                # Tope máximo y validación.
                excede = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones?limit=51",
                    headers=_headers(revisor),
                )
                assert excede.status_code == 422

                # Privacidad mismo tenant: cada usuario ve solo lo suyo.
                ids_revisor = {
                    item["id"]
                    for item in (
                        await client.get(
                            f"/empresas/{EMPRESA_A}/conversaciones?limit=50",
                            headers=_headers(revisor),
                        )
                    ).json()["items"]
                }
                assert ids_revisor == set(conv_revisor)
                assert conv_cliente not in ids_revisor
                ids_cliente = {
                    item["id"]
                    for item in (
                        await client.get(
                            f"/empresas/{EMPRESA_A}/conversaciones?limit=50",
                            headers=_headers(cliente),
                        )
                    ).json()["items"]
                }
                assert ids_cliente == {conv_cliente}

                # Admin/supervisor tampoco ve conversaciones ajenas.
                ids_admin = {
                    item["id"]
                    for item in (
                        await client.get(
                            f"/empresas/{EMPRESA_A}/conversaciones?limit=50",
                            headers=_headers(admin),
                        )
                    ).json()["items"]
                }
                assert conv_cliente not in ids_admin
                assert conv_revisor[0] not in ids_admin

                # Mensajes paginados propios con citas y marcadores guardados.
                mensajes_1 = await client.get(
                    f"/conversaciones/{conv_cliente}/mensajes?limit=1&offset=0",
                    headers=_headers(cliente),
                )
                assert mensajes_1.status_code == 200, mensajes_1.text
                datos_1 = mensajes_1.json()
                assert datos_1["total"] == 2
                assert datos_1["limit"] == 1
                assert len(datos_1["items"]) == 1
                mensajes_2 = await client.get(
                    f"/conversaciones/{conv_cliente}/mensajes?limit=1&offset=1",
                    headers=_headers(cliente),
                )
                assert mensajes_2.status_code == 200, mensajes_2.text
                assert datos_1["items"][0]["id"] != mensajes_2.json()["items"][0]["id"]
                assert datos_1["items"][0]["respuesta"]["citas"]
                assert "[F" in datos_1["items"][0]["respuesta"]["respuesta"]
                excede_mensajes = await client.get(
                    f"/conversaciones/{conv_cliente}/mensajes?limit=101",
                    headers=_headers(cliente),
                )
                assert excede_mensajes.status_code == 422

                # Ningún endpoint permite leer ni modificar mensajes ajenos.
                assert (
                    await client.get(
                        f"/conversaciones/{conv_cliente}/mensajes",
                        headers=_headers(revisor),
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/conversaciones/{conv_cliente}/mensajes",
                        headers=_headers(admin),
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/conversaciones/{conv_revisor[0]}/mensajes",
                        headers=_headers(cliente),
                    )
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/conversaciones/{conv_cliente}",
                        json={"titulo": "Intento ajeno"},
                        headers=_headers(revisor),
                    )
                ).status_code == 404
                assert (
                    await client.delete(
                        f"/conversaciones/{conv_cliente}",
                        headers=_headers(revisor),
                    )
                ).status_code == 404
                assert (
                    await client.delete(
                        f"/conversaciones/{conv_cliente}",
                        headers=_headers(admin),
                    )
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/conversaciones/{conv_revisor[0]}",
                        json={"titulo": "Intento ajeno"},
                        headers=_headers(cliente),
                    )
                ).status_code == 404

                # Otro usuario no puede añadir mensajes a conversación ajena
                # y el LLM no se llama antes de validar.
                llamadas_antes = llm.call_count
                ajeno = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": PREGUNTA, "conversacion_id": conv_cliente},
                    headers=_headers(revisor),
                )
                assert ajeno.status_code == 404
                assert llm.call_count == llamadas_antes

                # Aislamiento entre empresas: B no lista A y A no lista B.
                assert (
                    await client.get(
                        f"/empresas/{EMPRESA_B}/conversaciones",
                        headers=_headers(cliente),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/empresas/{EMPRESA_A}/conversaciones",
                        headers=_headers(token_b),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/conversaciones/{conv_b}/mensajes",
                        headers=_headers(cliente),
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/conversaciones/{conv_cliente}/mensajes",
                        headers=_headers(token_b),
                    )
                ).status_code == 404
                cruzada = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": PREGUNTA, "conversacion_id": conv_b},
                    headers=_headers(cliente),
                )
                assert cruzada.status_code == 404
                assert llm.call_count == llamadas_antes
                ids_b = {
                    item["id"]
                    for item in (
                        await client.get(
                            f"/empresas/{EMPRESA_B}/conversaciones",
                            headers=_headers(token_b),
                        )
                    ).json()["items"]
                }
                assert ids_b == {conv_b}

                # RLS directa con chullpi_rag: empresa + propietario.
                todos = [conv_cliente, *conv_revisor, conv_b]
                async with rag_engine.connect() as conn:
                    trans = await conn.begin()
                    await conn.execute(
                        text(f"SET LOCAL app.empresa_ids = '{EMPRESA_A}'")
                    )
                    await conn.execute(
                        text(f"SET LOCAL app.usuario_id = '{ID_REVISOR}'")
                    )
                    visibles = set(
                        (
                            await conn.execute(
                                text(
                                    "SELECT id::text FROM conversacion "
                                    "WHERE id = ANY(:ids)"
                                ),
                                {"ids": todos},
                            )
                        )
                        .scalars()
                        .all()
                    )
                    await trans.rollback()
                    assert visibles == set(conv_revisor)
                async with rag_engine.connect() as conn:
                    trans = await conn.begin()
                    await conn.execute(
                        text(f"SET LOCAL app.empresa_ids = '{EMPRESA_A}'")
                    )
                    sin_usuario = (
                        await conn.execute(
                            text(
                                "SELECT count(*) FROM conversacion "
                                "WHERE id = ANY(:ids)"
                            ),
                            {"ids": todos},
                        )
                    ).scalar_one()
                    await trans.rollback()
                    assert sin_usuario == 0
                async with rag_engine.connect() as conn:
                    trans = await conn.begin()
                    await conn.execute(
                        text(f"SET LOCAL app.empresa_ids = '{EMPRESA_B}'")
                    )
                    await conn.execute(
                        text(f"SET LOCAL app.usuario_id = '{ID_CLIENTE}'")
                    )
                    otra_empresa = (
                        await conn.execute(
                            text(
                                "SELECT count(*) FROM conversacion "
                                "WHERE id = ANY(:ids)"
                            ),
                            {"ids": todos},
                        )
                    ).scalar_one()
                    await trans.rollback()
                    assert otra_empresa == 0
        finally:
            app.dependency_overrides.clear()
            await _limpiar_por_modelo(owner, modelo)
            await _borrar_usuario_temporal(owner, usuario_b)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_borrado_logico_renombrado_auditoria_y_titulo() -> None:
    async def run() -> None:
        await seed()
        await asegurar_corpus_prueba()
        owner = create_async_engine(settings.database_url_owner)
        modelo = f"fake-conv-{uuid4().hex[:8]}"
        llm = FakeLLMProviderGuion({"": "redactado"}, model=modelo)
        app.dependency_overrides[get_rag_providers] = lambda: _proveedores(llm)
        try:
            await _limpiar_por_modelo(owner, modelo)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                cliente = await _login(client, "cliente@example.test")
                pregunta_larga = PREGUNTA
                assert len(pregunta_larga) > 60
                titulo_esperado = " ".join(pregunta_larga.split())[:60]
                creada = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": pregunta_larga},
                    headers=_headers(cliente),
                )
                assert creada.status_code == 200, creada.text
                conv_id = creada.json()["conversacion_id"]
                listado = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones",
                    headers=_headers(cliente),
                )
                assert listado.status_code == 200, listado.text
                conversacion = next(
                    item
                    for item in listado.json()["items"]
                    if item["id"] == conv_id
                )
                assert conversacion["titulo"] == titulo_esperado
                assert len(conversacion["titulo"]) <= 60

                segunda = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={
                        "pregunta": "¿Otra pregunta en la misma conversación?",
                        "conversacion_id": conv_id,
                    },
                    headers=_headers(cliente),
                )
                assert segunda.status_code == 200, segunda.text
                assert segunda.json()["conversacion_id"] == conv_id
                # El título no cambia con el segundo mensaje.
                listado = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones",
                    headers=_headers(cliente),
                )
                titulo_actual = next(
                    item["titulo"]
                    for item in listado.json()["items"]
                    if item["id"] == conv_id
                )
                assert titulo_actual == titulo_esperado

                renombrada = await client.patch(
                    f"/conversaciones/{conv_id}",
                    json={"titulo": "  Mi consulta renombrada  "},
                    headers=_headers(cliente),
                )
                assert renombrada.status_code == 200, renombrada.text
                assert renombrada.json()["titulo"] == "Mi consulta renombrada"
                vacio = await client.patch(
                    f"/conversaciones/{conv_id}",
                    json={"titulo": "   "},
                    headers=_headers(cliente),
                )
                assert vacio.status_code == 422

                async with owner.connect() as conn:
                    auditoria_renombrar = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT antes, despues, accion, entidad
                                    FROM bitacora
                                    WHERE entidad = 'conversacion'
                                      AND entidad_id = :id
                                      AND accion = 'conversacion_renombrar'
                                    """
                                ),
                                {"id": conv_id},
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert len(auditoria_renombrar) == 1
                    fila = auditoria_renombrar[0]
                    assert set(fila["antes"]) == {
                        "conversacion_id",
                        "empresa_id",
                        "owner_id",
                    }
                    assert set(fila["despues"]) == {
                        "conversacion_id",
                        "empresa_id",
                        "owner_id",
                    }
                    texto_auditoria = str(fila["antes"]) + str(fila["despues"])
                    assert "Mi consulta renombrada" not in texto_auditoria
                    assert titulo_esperado not in texto_auditoria
                    assert PREGUNTA[:20] not in texto_auditoria

                eliminada = await client.delete(
                    f"/conversaciones/{conv_id}",
                    headers=_headers(cliente),
                )
                assert eliminada.status_code == 200, eliminada.text
                assert eliminada.json()["eliminada_en"]

                # Borrado lógico: la fila y sus mensajes siguen intactos.
                async with owner.connect() as conn:
                    fila_conv = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT eliminada_en, titulo
                                    FROM conversacion WHERE id = :id
                                    """
                                ),
                                {"id": conv_id},
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert fila_conv["eliminada_en"] is not None
                    assert fila_conv["titulo"] == "Mi consulta renombrada"
                    mensajes = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT pregunta, conversacion_id::text,
                                        respuesta
                                    FROM consulta_ia
                                    WHERE conversacion_id = :id
                                    ORDER BY creado_en, id
                                    """
                                ),
                                {"id": conv_id},
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert len(mensajes) == 2
                    assert mensajes[0]["pregunta"] == pregunta_larga
                    assert all(m["conversacion_id"] == conv_id for m in mensajes)
                    assert mensajes[0]["respuesta"]["citas"]
                    auditoria_eliminar = (
                        (
                            await conn.execute(
                                text(
                                    """
                                    SELECT antes, despues
                                    FROM bitacora
                                    WHERE entidad = 'conversacion'
                                      AND entidad_id = :id
                                      AND accion = 'conversacion_eliminar'
                                    """
                                ),
                                {"id": conv_id},
                            )
                        )
                        .mappings()
                        .all()
                    )
                    assert len(auditoria_eliminar) == 1
                    assert set(auditoria_eliminar[0]["antes"]) == {
                        "conversacion_id",
                        "empresa_id",
                        "owner_id",
                    }
                    assert "Mi consulta renombrada" not in str(
                        auditoria_eliminar[0]
                    )

                # Excluida de lista, mensajes y nuevas consultas.
                listado = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones",
                    headers=_headers(cliente),
                )
                assert conv_id not in {
                    item["id"] for item in listado.json()["items"]
                }
                assert (
                    await client.get(
                        f"/conversaciones/{conv_id}/mensajes",
                        headers=_headers(cliente),
                    )
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/conversaciones/{conv_id}",
                        json={"titulo": "No permitido"},
                        headers=_headers(cliente),
                    )
                ).status_code == 404
                llamadas_antes = llm.call_count
                sobre_eliminada = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": PREGUNTA, "conversacion_id": conv_id},
                    headers=_headers(cliente),
                )
                assert sobre_eliminada.status_code == 404
                assert llm.call_count == llamadas_antes
                assert (
                    await client.delete(
                        f"/conversaciones/{conv_id}",
                        headers=_headers(cliente),
                    )
                ).status_code == 404
        finally:
            app.dependency_overrides.clear()
            await _limpiar_por_modelo(owner, modelo)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_cliente_chatea_ve_historial_y_no_accede_a_evaluaciones() -> None:
    async def run() -> None:
        await seed()
        await asegurar_corpus_prueba()
        owner = create_async_engine(settings.database_url_owner)
        modelo = f"fake-conv-{uuid4().hex[:8]}"
        llm = FakeLLMProviderGuion({"": "redactado"}, model=modelo)
        app.dependency_overrides[get_rag_providers] = lambda: _proveedores(llm)
        try:
            await _limpiar_por_modelo(owner, modelo)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                cliente = await _login(client, "cliente@example.test")
                respuesta = await client.post(
                    f"/empresas/{EMPRESA_A}/chat",
                    json={"pregunta": PREGUNTA},
                    headers=_headers(cliente),
                )
                assert respuesta.status_code == 200, respuesta.text
                datos = respuesta.json()
                conv_id = datos["conversacion_id"]
                consulta_id = datos["consulta_ia_id"]
                assert datos["citas"]
                assert "[F" in datos["respuesta"]

                historial = await client.get(
                    f"/empresas/{EMPRESA_A}/conversaciones",
                    headers=_headers(cliente),
                )
                assert historial.status_code == 200, historial.text
                assert conv_id in {
                    item["id"] for item in historial.json()["items"]
                }
                mensajes = await client.get(
                    f"/conversaciones/{conv_id}/mensajes",
                    headers=_headers(cliente),
                )
                assert mensajes.status_code == 200, mensajes.text
                item = mensajes.json()["items"][-1]
                assert item["id"] == consulta_id
                assert item["pregunta"] == PREGUNTA
                assert item["respuesta"]["respuesta"] == datos["respuesta"]
                assert item["respuesta"]["citas"] == datos["citas"]
                assert item["respuesta"]["fragmentos_usados"] == (
                    datos["fragmentos_usados"]
                )

                # Cliente sigue sin acceso a evaluación/entrenamiento.
                listar_eval = await client.get(
                    f"/empresas/{EMPRESA_A}/evaluaciones",
                    headers=_headers(cliente),
                )
                assert listar_eval.status_code == 403
                crear_eval = await client.post(
                    f"/empresas/{EMPRESA_A}/consultas/{consulta_id}/evaluaciones",
                    json={"accion": "guardar"},
                    headers=_headers(cliente),
                )
                assert crear_eval.status_code == 403
        finally:
            app.dependency_overrides.clear()
            await _limpiar_por_modelo(owner, modelo)
            await owner.dispose()
            await rag_engine.dispose()
            await app_engine.dispose()

    asyncio.run(run())


def test_grants_minimos_de_conversacion() -> None:
    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        app_engine_rls = create_async_engine(settings.database_url_app)
        rag = create_async_engine(settings.database_url_rag)
        empresa_id = EMPRESA_A
        usuario_id = ID_CLIENTE
        conv_id = uuid4()
        try:
            async with app_engine_rls.connect() as conn:
                privilegios_app = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                                has_table_privilege(current_user, 'conversacion', 'SELECT'),
                                has_table_privilege(current_user, 'conversacion', 'INSERT'),
                                has_table_privilege(current_user, 'conversacion', 'DELETE'),
                                has_column_privilege(current_user, 'conversacion', 'titulo', 'UPDATE'),
                                has_column_privilege(current_user, 'conversacion', 'actualizada_en', 'UPDATE'),
                                has_column_privilege(current_user, 'conversacion', 'eliminada_en', 'UPDATE'),
                                has_column_privilege(current_user, 'conversacion', 'owner_id', 'UPDATE')
                            """
                        )
                    )
                ).one()
                assert tuple(privilegios_app) == (
                    True,
                    False,
                    False,
                    True,
                    True,
                    True,
                    False,
                )
            async with rag.connect() as conn:
                privilegios_rag = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                                has_table_privilege(current_user, 'consulta_ia', 'SELECT'),
                                has_table_privilege(current_user, 'consulta_ia', 'UPDATE'),
                                has_table_privilege(current_user, 'consulta_ia', 'DELETE'),
                                has_table_privilege(current_user, 'conversacion', 'SELECT'),
                                has_table_privilege(current_user, 'conversacion', 'INSERT'),
                                has_table_privilege(current_user, 'conversacion', 'DELETE'),
                                has_column_privilege(current_user, 'conversacion', 'actualizada_en', 'UPDATE'),
                                has_column_privilege(current_user, 'conversacion', 'titulo', 'UPDATE'),
                                has_column_privilege(current_user, 'conversacion', 'eliminada_en', 'UPDATE')
                            """
                        )
                    )
                ).one()
                assert tuple(privilegios_rag) == (
                    True,
                    False,
                    False,
                    True,
                    True,
                    False,
                    True,
                    False,
                    False,
                )
            async with owner.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO conversacion (id, empresa_id, owner_id, titulo)
                        VALUES (:id, :empresa_id, :owner_id, 'Prueba grants')
                        """
                    ),
                    {
                        "id": conv_id,
                        "empresa_id": empresa_id,
                        "owner_id": usuario_id,
                    },
                )
            # chullpi_rag puede actualizar solo actualizada_en con su contexto RLS.
            async with rag.begin() as conn:
                await conn.execute(
                    text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                )
                await conn.execute(
                    text(f"SET LOCAL app.usuario_id = '{usuario_id}'")
                )
                resultado = await conn.execute(
                    text(
                        """
                        UPDATE conversacion
                        SET actualizada_en = now()
                        WHERE id = :id
                          AND empresa_id = :empresa_id
                          AND owner_id = :owner_id
                        """
                    ),
                    {
                        "id": conv_id,
                        "empresa_id": empresa_id,
                        "owner_id": usuario_id,
                    },
                )
                assert resultado.rowcount == 1

            for sentencia in (
                "UPDATE conversacion SET titulo = titulo WHERE false",
                "DELETE FROM conversacion WHERE false",
            ):
                with pytest.raises(DBAPIError) as error:
                    async with rag.begin() as conn:
                        await conn.execute(
                            text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                        )
                        await conn.execute(
                            text(f"SET LOCAL app.usuario_id = '{usuario_id}'")
                        )
                        await conn.execute(text(sentencia))
                assert "permission denied" in str(error.value).lower()

            with pytest.raises(DBAPIError) as error:
                async with app_engine_rls.begin() as conn:
                    await conn.execute(
                        text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                    )
                    await conn.execute(
                        text(f"SET LOCAL app.usuario_id = '{usuario_id}'")
                    )
                    await conn.execute(
                        text(
                            """
                            INSERT INTO conversacion (
                                empresa_id, owner_id, titulo
                            ) VALUES (:empresa_id, :owner_id, 'No permitido')
                            """
                        ),
                        {"empresa_id": empresa_id, "owner_id": usuario_id},
                    )
            assert "permission denied" in str(error.value).lower()

            with pytest.raises(DBAPIError) as error:
                async with app_engine_rls.begin() as conn:
                    await conn.execute(
                        text(f"SET LOCAL app.empresa_ids = '{empresa_id}'")
                    )
                    await conn.execute(
                        text(f"SET LOCAL app.usuario_id = '{usuario_id}'")
                    )
                    await conn.execute(
                        text("DELETE FROM conversacion WHERE false")
                    )
            assert "permission denied" in str(error.value).lower()
        finally:
            async with owner.begin() as conn:
                await conn.execute(
                    text("DELETE FROM conversacion WHERE id = :id"),
                    {"id": conv_id},
                )
            await rag.dispose()
            await app_engine_rls.dispose()
            await owner.dispose()

    asyncio.run(run())
