from uuid import uuid4

from fastapi import APIRouter, Depends, Query

from api.nucleo.auditoria import registrar
from api.nucleo.db import sesion_app
from api.nucleo.errores import NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual

rutas = APIRouter()


def _denegacion(perfil: Perfil, id_cliente: str) -> None:
    with sesion_app(perfil.id_actor) as con:
        registrar(con, uuid4(), perfil.id_actor, "acceso_denegado_o_inexistente", id_cliente=id_cliente)


@rutas.get("/clientes")
def listar_clientes(texto: str = Query(default=""), perfil: Perfil = Depends(perfil_actual)) -> list[dict[str, str]]:
    with sesion_app(perfil.id_actor) as con:
        return con.execute(
            "SELECT id_cliente, razon_social, region, tipo_contrato FROM cliente "
            "WHERE strpos(sin_tildes(razon_social), sin_tildes(%s)) > 0 OR id_cliente = upper(trim(%s)) ORDER BY id_cliente",
            (texto, texto),
        ).fetchall()


@rutas.get("/clientes/{id_cliente}")
def obtener_cliente(id_cliente: str, perfil: Perfil = Depends(perfil_actual)) -> dict[str, str]:
    with sesion_app(perfil.id_actor) as con:
        fila = con.execute(
            "SELECT id_cliente, razon_social, region, tipo_contrato FROM cliente WHERE id_cliente = %s",
            (id_cliente,),
        ).fetchone()
    if fila is None:
        _denegacion(perfil, id_cliente)
        raise NoEncontrado()
    return fila
