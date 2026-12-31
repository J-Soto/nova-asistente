from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb


def registrar(
    con: Connection,
    traza: UUID,
    id_actor: str,
    evento: str,
    *,
    id_cliente: str | None = None,
    solicitado_por: str = "persona",
    ejecutado_por: str = "sistema",
    **detalle: Any,
) -> None:
    con.execute(
        "INSERT INTO auditoria (traza, id_actor, id_cliente, evento, solicitado_por, ejecutado_por, detalle) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (traza, id_actor, id_cliente, evento, solicitado_por, ejecutado_por, Jsonb(detalle)),
    )
