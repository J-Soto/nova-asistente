import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout

from api.nucleo.config import obtener_configuracion
from api.nucleo.db import conexion_admin
from api.nucleo.errores import ErrorNova
from api.rutas import (
    auditoria,
    casos,
    citas,
    clientes,
    conversaciones,
    ingesta,
    pedidos,
    sesion,
)

logger = logging.getLogger(__name__)
app = FastAPI(title="Nova", docs_url=None, redoc_url=None, openapi_url=None)
_CABECERAS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}


@app.middleware("http")
async def proteger(request: Request, siguiente: Callable[[Request], Awaitable[Response]]) -> Response:
    respuesta = await siguiente(request)
    respuesta.headers.update(_CABECERAS)
    if request.url.path.startswith("/api/"):
        respuesta.headers["Cache-Control"] = "no-store"
    if not obtener_configuracion().es_local:
        respuesta.headers["Strict-Transport-Security"] = "max-age=31536000"
    return respuesta


@app.exception_handler(ErrorNova)
def manejar_error(_: Request, error: ErrorNova) -> JSONResponse:
    return JSONResponse(
        status_code=error.codigo_http, content={"error": {"tipo": error.tipo, "mensaje": error.mensaje, **error.extra}}
    )


@app.exception_handler(RequestValidationError)
def manejar_dato_invalido(_: Request, error: RequestValidationError) -> JSONResponse:
    """No devuelve lo recibido: puede traer datos o caracteres que ni siquiera se pueden escribir en la respuesta."""
    campos = sorted({str(e["loc"][-1]) for e in error.errors()})
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "tipo": "dato_invalido",
                "mensaje": "Falta un dato, no tiene el formato esperado o es demasiado largo.",
                "campos": [c for c in campos if c.isascii()],
            }
        },
    )


@app.exception_handler(psycopg.DataError)
@app.exception_handler(UnicodeEncodeError)
def manejar_texto_ilegible(_: Request, error: Exception) -> JSONResponse:
    logger.warning("Dato que la base no acepta: %s", type(error).__name__)
    return JSONResponse(
        status_code=422,
        content={"error": {"tipo": "dato_invalido", "mensaje": "El texto tiene caracteres que no se pueden usar."}},
    )


@app.get("/api/salud")
def salud() -> dict[str, object]:
    cfg = obtener_configuracion()
    try:
        with conexion_admin().connection(timeout=3) as con:
            con.execute("SELECT 1")
    except (psycopg.Error, PoolTimeout) as error:
        raise ErrorNova(503, "sin_base", "La base de datos no responde.") from error
    modelo = cfg.modelo_nombre if cfg.modelo_externo or cfg.modelo_proveedor == "local" else cfg.modelo_proveedor
    return {
        "estado": "ok",
        "proveedor": cfg.modelo_proveedor,
        "modelo": modelo,
        "motivo_sin_ia": cfg.motivo_sin_ia,
        "permite_reiniciar": cfg.es_local,
        "requiere_codigo": bool(cfg.codigo_acceso),
        "vectores": {
            "proveedor": cfg.vectores_proveedor,
            "modelo": cfg.vectores_nombre if cfg.vectores_proveedor != "ninguno" else None,
            "dimensiones": cfg.vectores_dimensiones,
        },
    }


for modulo in (auditoria, casos, citas, clientes, conversaciones, ingesta, pedidos, sesion):
    app.include_router(modulo.rutas, prefix="/api")

dist = Path(__file__).resolve().parents[1] / "web" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True), name="web")
