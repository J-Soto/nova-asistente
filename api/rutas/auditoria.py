from uuid import UUID

from fastapi import APIRouter, Depends

from api.nucleo.db import sesion_app
from api.nucleo.identidad import Perfil, perfil_actual

rutas = APIRouter()


@rutas.get("/auditoria/{traza}")
def obtener_auditoria(traza: UUID, perfil: Perfil = Depends(perfil_actual)) -> list[dict[str, object]]:
    with sesion_app(perfil.id_actor) as con:
        filas = con.execute(
            "SELECT id_evento,momento,traza,id_cliente,evento,solicitado_por,ejecutado_por,detalle "
            "FROM auditoria WHERE traza=%s ORDER BY id_evento",
            (traza,),
        ).fetchall()
    return filas
