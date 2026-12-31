from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from api import casos
from api.asistente.cierre import con_guion
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import reiniciar_operacion, sesion_app
from api.nucleo.errores import NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual
from pipeline.erp import cargar_erp

rutas = APIRouter()


class CamposEditables(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tipo: Literal["devolucion", "garantia", "producto", "entrega"] | None = None
    descripcion: str | None = Field(None, min_length=1, max_length=casos.MAXIMO_DESCRIPCION)
    id_pedido: str | None = Field(None, max_length=40)

    @field_validator("id_pedido")
    @classmethod
    def _pedido(cls, valor: str | None) -> str | None:
        return con_guion(valor).upper() if valor else None

    @field_validator("tipo", "descripcion")
    @classmethod
    def _con_valor(cls, valor: str | None) -> str:
        if valor is None:
            raise ValueError("Este campo no puede quedar vacío.")
        return valor


class CambiosCaso(BaseModel):
    huella: str  # la versión que veía quien edita
    cambios: CamposEditables


class ConfirmacionCaso(BaseModel):
    huella: str
    simular_corte: bool = False


def _borrador(perfil: Perfil, id_operacion: UUID, conversacion: UUID) -> tuple[str, dict[str, Any]]:
    try:
        return _leer_borrador(perfil, id_operacion, conversacion)
    except NoEncontrado:  # se audita con la lectura ya cerrada, para no ocupar dos conexiones a la vez
        casos._auditar_denegacion(perfil)
        raise


def _leer_borrador(perfil: Perfil, id_operacion: UUID, conversacion: UUID) -> tuple[str, dict[str, Any]]:
    with sesion_app(perfil.id_actor) as con:
        hilo = con.execute(
            "SELECT id_cliente FROM conversacion WHERE id_conversacion=%s AND id_actor=%s",
            (conversacion, perfil.id_actor),
        ).fetchone()
    if hilo is None or hilo["id_cliente"] is None:
        raise NoEncontrado()
    cliente = hilo["id_cliente"]
    with sesion_app(perfil.id_actor, cliente) as con:
        fila = casos._fila(con, str(id_operacion))
        casos._perfil_autorizado(perfil, fila)
        if fila["id_conversacion"] != conversacion or fila["id_cliente"] != cliente:
            raise NoEncontrado()
        return cliente, fila


@rutas.patch("/borradores/{id_operacion}")
def editar(
    id_operacion: UUID, cuerpo: CambiosCaso, conversacion: UUID = Query(), perfil: Perfil = Depends(perfil_actual)
) -> dict[str, Any]:
    cliente, _ = _borrador(perfil, id_operacion, conversacion)
    with sesion_app(perfil.id_actor, cliente) as con:
        return casos.editar(con, str(id_operacion), cuerpo.cambios.model_dump(exclude_unset=True), cuerpo.huella)


@rutas.post("/borradores/{id_operacion}/confirmaciones")
def confirmar(
    id_operacion: UUID,
    cuerpo: ConfirmacionCaso,
    response: Response,
    conversacion: UUID = Query(),
    perfil: Perfil = Depends(perfil_actual),
) -> dict[str, Any]:
    cliente, _ = _borrador(perfil, id_operacion, conversacion)
    resultado = casos.confirmar(perfil, cliente, str(id_operacion), cuerpo.huella, cuerpo.simular_corte)
    response.status_code = 202 if resultado["estado"] in {"ejecutando", "incierto"} else 200
    return resultado


@rutas.post("/borradores/{id_operacion}/conciliar")
def conciliar(
    id_operacion: UUID, response: Response, conversacion: UUID = Query(), perfil: Perfil = Depends(perfil_actual)
) -> dict[str, Any]:
    cliente, _ = _borrador(perfil, id_operacion, conversacion)
    resultado = casos.conciliar(perfil, cliente, str(id_operacion))
    response.status_code = 202 if resultado["estado"] in {"ejecutando", "incierto"} else 200
    return resultado


@rutas.get("/borradores/{id_operacion}")
def consultar(
    id_operacion: UUID, conversacion: UUID = Query(), perfil: Perfil = Depends(perfil_actual)
) -> dict[str, Any]:
    _, fila = _borrador(perfil, id_operacion, conversacion)
    if fila["estado"] != "propuesto":
        return casos._respuesta(fila)
    contenido = fila["contenido"]
    return casos._respuesta(
        fila,
        *casos._buscar_parecidos(fila["id_cuenta_crm"], contenido.get("id_pedido"), contenido["tipo"], fila["id_caso"]),
    )


def _cuentas_visibles(id_actor: str) -> dict[str, str]:
    """El CRM no conoce las regiones: PostgreSQL dice qué clientes ve este agente y cuál es su cuenta."""
    with sesion_app(id_actor) as con:
        clientes = con.execute("SELECT id_cliente,razon_social FROM cliente").fetchall()
    cuentas = {}
    for cliente in clientes:
        with sesion_app(id_actor, cliente["id_cliente"]) as con:
            cuentas |= {
                fila["id_cuenta_crm"]: cliente["razon_social"]
                for fila in con.execute("SELECT id_cuenta_crm FROM cliente_equivalencia WHERE estado='verificada'")
            }
    return cuentas


@rutas.get("/crm/control")
def control(perfil: Perfil = Depends(perfil_actual)) -> list[dict[str, Any]]:
    if perfil.rol != "agente":
        raise NoEncontrado()
    with casos._crm() as cliente_http:
        respuesta = cliente_http.get("/control")
        respuesta.raise_for_status()
    visibles = _cuentas_visibles(perfil.id_actor)
    return [
        {**caso, "razon_social": visibles[caso["id_cliente"]]}
        for caso in respuesta.json()
        if caso["id_cliente"] in visibles
    ]


@rutas.post("/demo/reiniciar")
def reiniciar(perfil: Perfil = Depends(perfil_actual)) -> dict[str, str]:
    # Borra la operación de todos: publicada, nadie debe poder hacerlo desde la pantalla.
    if perfil.rol != "agente" or not obtener_configuracion().es_local:
        raise NoEncontrado()
    with casos._crm() as cliente_http:
        respuesta = cliente_http.post("/control/reiniciar")
        respuesta.raise_for_status()
    reiniciar_operacion()
    cargar_erp()
    return respuesta.json()
