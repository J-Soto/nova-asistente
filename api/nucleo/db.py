from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from api.nucleo.config import obtener_configuracion

if TYPE_CHECKING:
    from pixeltable_pgserver import PostgresServer

_admin_pool: ConnectionPool | None = None
_app_pool: ConnectionPool | None = None
_ingesta_pool: ConnectionPool | None = None
_servidor: PostgresServer | None = None


def _url_admin() -> str:
    global _servidor
    configuracion = obtener_configuracion()
    if configuracion.database_url_admin:
        return configuracion.database_url_admin
    if _servidor is None:
        directorio = configuracion.datos_dir / "pg"
        from pixeltable_pgserver import PostgresServer

        _servidor = PostgresServer(directorio, cleanup_mode="stop")
        _servidor.start()
    return _servidor.get_uri(database="postgres")


def _pool_admin() -> ConnectionPool:
    global _admin_pool
    if _admin_pool is None:
        _admin_pool = ConnectionPool(_url_admin(), kwargs={"row_factory": dict_row}, min_size=1, max_size=5, open=True)
    return _admin_pool


def _url_rol(rol: str, clave: str) -> str:
    return psycopg.conninfo.make_conninfo(_url_admin(), user=rol, password=clave)


def _pool_rol(rol: str) -> ConnectionPool:
    global _app_pool, _ingesta_pool
    configuracion = obtener_configuracion()
    if rol == "nova_app":
        if _app_pool is None:
            _app_pool = ConnectionPool(
                _url_rol(rol, configuracion.clave_nova_app),
                kwargs={"row_factory": dict_row},
                min_size=1,
                max_size=10,
                open=True,
            )
        return _app_pool
    if _ingesta_pool is None:
        _ingesta_pool = ConnectionPool(
            _url_rol(rol, configuracion.clave_nova_ingesta),
            kwargs={"row_factory": dict_row},
            min_size=1,
            max_size=3,
            open=True,
        )
    return _ingesta_pool


@contextmanager
def sesion_app(id_actor: str, cliente_activo: str | None = None, verificado: bool = False) -> Iterator[Connection]:
    with _pool_rol("nova_app").connection() as con:
        with con.transaction():
            con.execute("SELECT set_config('app.actor', %s, true)", (id_actor,))
            con.execute("SELECT set_config('app.cliente_activo', %s, true)", (cliente_activo or "",))
            con.execute("SELECT set_config('app.verificado', %s, true)", ("si" if verificado else "",))
            yield con


@contextmanager
def sesion_ingesta() -> Iterator[Connection]:
    with _pool_rol("nova_ingesta").connection() as con:
        with con.transaction():
            yield con


def preparar_base() -> None:
    from api.nucleo.config import obtener_configuracion

    configuracion = obtener_configuracion()
    if configuracion.vectores_proveedor != "ninguno" and configuracion.vectores_dimensiones != 1024:
        raise ValueError("VECTORES_DIMENSIONES debe ser 1024: es el tamaño de la columna en la base.")
    with _pool_admin().connection() as con, con.transaction():
        con.execute("SELECT pg_advisory_xact_lock(842001)")  # se libera solo, también si algo falla
        for rol, clave in (
            ("nova_app", configuracion.clave_nova_app),
            ("nova_ingesta", configuracion.clave_nova_ingesta),
        ):
            existe = con.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (rol,)).fetchone()
            if not existe:
                con.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(rol), sql.Literal(clave)))
            else:
                con.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(rol), sql.Literal(clave)))
        con.execute(
            "CREATE TABLE IF NOT EXISTS nova_migracion (archivo text PRIMARY KEY, aplicada_en timestamptz NOT NULL DEFAULT now())"
        )
        raiz = Path(__file__).resolve().parents[2]
        for archivo in sorted((raiz / "sql").glob("*.sql")):
            if con.execute("SELECT 1 FROM nova_migracion WHERE archivo = %s", (archivo.name,)).fetchone():
                continue
            con.execute(archivo.read_text(encoding="utf-8"))
            con.execute("INSERT INTO nova_migracion (archivo) VALUES (%s)", (archivo.name,))
        con.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nova_app")


def reiniciar_operacion() -> None:
    with _pool_admin().connection() as con, con.transaction():
        con.execute("TRUNCATE turno, conversacion, borrador_caso, auditoria RESTART IDENTITY CASCADE")


def cerrar_pools() -> None:
    global _admin_pool, _app_pool, _ingesta_pool, _servidor
    for pool in (_app_pool, _ingesta_pool, _admin_pool):
        if pool is not None:
            pool.close()
    _admin_pool = _app_pool = _ingesta_pool = None
    if _servidor is not None:
        _servidor.stop()
        _servidor = None


def conexion_admin() -> ConnectionPool:
    return _pool_admin()
