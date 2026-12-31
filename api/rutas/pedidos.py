from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query

from api.frescura import frescura
from api.nucleo.auditoria import registrar
from api.nucleo.db import sesion_app
from api.nucleo.errores import NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual

rutas = APIRouter()


def _denegacion(perfil: Perfil, id_cliente: str | None, id_pedido: str) -> None:
    with sesion_app(perfil.id_actor) as con:
        registrar(
            con,
            uuid4(),
            perfil.id_actor,
            "acceso_denegado_o_inexistente",
            id_cliente=id_cliente,
            solicitado_por="persona",
            ejecutado_por="sistema",
            id_pedido=id_pedido,
        )


@rutas.get("/pedidos/{id_pedido}")
def obtener_pedido(
    id_pedido: str, conversacion: UUID = Query(), perfil: Perfil = Depends(perfil_actual)
) -> dict[str, object]:
    with sesion_app(perfil.id_actor) as con:
        fila_conversacion = con.execute(
            "SELECT id_cliente FROM conversacion WHERE id_conversacion = %s", (conversacion,)
        ).fetchone()
    if fila_conversacion is None or fila_conversacion["id_cliente"] is None:
        _denegacion(perfil, None, id_pedido)
        raise NoEncontrado()
    id_cliente = fila_conversacion["id_cliente"]
    with sesion_app(perfil.id_actor, id_cliente) as con:
        pedido = con.execute(
            "SELECT id_pedido, id_cliente, fecha, estatus, fecha_estimada_entrega, fecha_entrega_real, "
            "monto, sku, corte_origen FROM pedido WHERE id_pedido = %s",
            (id_pedido,),
        ).fetchone()
    if pedido is None:
        _denegacion(perfil, id_cliente, id_pedido)
        raise NoEncontrado()
    pedido["monto"] = str(pedido["monto"])
    pedido["frescura"] = frescura(pedido["corte_origen"])
    if pedido["frescura"] == "vencida":
        pedido["estatus"] = None
    return pedido
