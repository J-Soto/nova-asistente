from __future__ import annotations

from typing import Any
from unicodedata import normalize
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from api.asistente.turno import (
    cargar_contexto,
    guardar_turno,
    procesar_turno,
    reservar_turno,
)
from api.nucleo.auditoria import registrar
from api.nucleo.db import sesion_app
from api.nucleo.errores import NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual

rutas = APIRouter()


class SolicitudConversacion(BaseModel):
    id_cliente: str | None = Field(None, min_length=1, max_length=40)
    interlocutor_verificado: bool = False


class SolicitudTurno(BaseModel):
    texto: str = Field(min_length=1, max_length=6000)

    @field_validator("texto", mode="before")
    @classmethod
    def _legible(cls, valor: Any) -> Any:
        """Al pegar pueden venir caracteres nulos o emojis cortados que la base no guarda."""
        return valor.replace("\x00", " ").encode("utf-8", "ignore").decode() if isinstance(valor, str) else valor

    @field_validator("texto")
    @classmethod
    def _limpio(cls, valor: str) -> str:
        valor = normalize("NFC", valor).strip()  # una tilde escrita aparte ocultaría el nombre de un cliente
        if not valor:
            raise ValueError("Escribe una consulta.")
        return valor


def _fila(con: Any, id_conversacion: UUID, actor: str) -> dict[str, Any]:
    fila = con.execute(
        """SELECT id_conversacion,id_actor,id_cliente,interlocutor_verificado,creada_en
        FROM conversacion WHERE id_conversacion=%s AND id_actor=%s""",
        (id_conversacion, actor),
    ).fetchone()
    if fila is None:
        raise NoEncontrado()
    return fila


def _solo_visibles(respuesta: dict[str, Any], visibles: set[str]) -> dict[str, Any]:
    """Una conversación sin cliente guarda sugerencias: al releerla valen los permisos de hoy."""

    def filtrar(candidatos: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [c for c in candidatos if c["id_cliente"] in visibles]

    pasos = [
        {**p, "resultado": {**p["resultado"], "candidatos": filtrar(p["resultado"]["candidatos"])}}
        if "candidatos" in p["resultado"]
        else p
        for p in respuesta.get("pasos", [])
    ]
    return {**respuesta, "candidatos": filtrar(respuesta.get("candidatos", [])), "pasos": pasos}


@rutas.post("/conversaciones")
def crear_conversacion(solicitud: SolicitudConversacion, perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any]:
    solicitud.id_cliente = (
        solicitud.id_cliente or perfil.id_cliente
    )  # quien entra como cliente siempre consulta su cuenta
    if solicitud.id_cliente:
        with sesion_app(perfil.id_actor) as con:
            visible = con.execute("SELECT 1 FROM cliente WHERE id_cliente=%s", (solicitud.id_cliente,)).fetchone()
            if visible is None:
                registrar(
                    con,
                    uuid4(),
                    perfil.id_actor,
                    "acceso_denegado_o_inexistente",
                    id_cliente=solicitud.id_cliente,
                    solicitado_por="persona",
                    ejecutado_por="sistema",
                    recurso="conversacion",
                )
        if visible is None:
            raise NoEncontrado()
    with sesion_app(perfil.id_actor, solicitud.id_cliente) as con:
        fila = con.execute(
            """INSERT INTO conversacion(id_actor,id_cliente,interlocutor_verificado)
            VALUES(%s,%s,%s) RETURNING *""",
            (perfil.id_actor, solicitud.id_cliente, solicitud.interlocutor_verificado),
        ).fetchone()
        if solicitud.id_cliente and solicitud.interlocutor_verificado:
            registrar(
                con,
                uuid4(),
                perfil.id_actor,
                "interlocutor_verificado",
                id_cliente=solicitud.id_cliente,
                solicitado_por="persona",
                ejecutado_por="persona",
                conversacion=str(fila["id_conversacion"]),
            )
        return {**fila, "id_conversacion": str(fila["id_conversacion"])}


@rutas.get("/conversaciones/{id_conversacion}")
def obtener_conversacion(id_conversacion: UUID, perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any]:
    with sesion_app(perfil.id_actor) as con:
        conversacion = _fila(con, id_conversacion, perfil.id_actor)
        turnos = con.execute(
            """SELECT id_turno,traza,pregunta,respuesta,creado_en FROM turno
            WHERE id_conversacion=%s ORDER BY creado_en,id_turno""",
            (id_conversacion,),
        ).fetchall()
        visibles = {fila["id_cliente"] for fila in con.execute("SELECT id_cliente FROM cliente")}
    return {
        **conversacion,
        "id_conversacion": str(conversacion["id_conversacion"]),
        "turnos": [
            {
                **turno,
                "id_turno": str(turno["id_turno"]),
                "traza": str(turno["traza"]),
                "respuesta": _solo_visibles(turno["respuesta"], visibles),
            }
            for turno in turnos
        ],
    }


@rutas.post("/conversaciones/{id_conversacion}/turnos")
def crear_turno(
    id_conversacion: UUID,
    solicitud: SolicitudTurno,
    perfil: Perfil = Depends(perfil_actual),
) -> dict[str, Any]:
    texto = solicitud.texto
    conversacion = cargar_contexto(perfil.id_actor, id_conversacion)
    with reservar_turno(perfil.id_actor):
        respuesta = procesar_turno(perfil.id_actor, conversacion, texto)
        guardar_turno(perfil.id_actor, conversacion, texto, respuesta)
    return respuesta
