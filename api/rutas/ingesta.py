from __future__ import annotations

from threading import Lock
from typing import Any

from fastapi import APIRouter, Depends

from api.nucleo.db import sesion_app, sesion_ingesta
from api.nucleo.errores import ErrorNova, NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual
from pipeline.documentos import procesar_documento

rutas = APIRouter()
_procesando = Lock()


def _agente(perfil: Perfil) -> None:
    if perfil.rol != "agente":
        raise ErrorNova(403, "sin_permiso", "Solo disponible para agentes.")


@rutas.get("/ingesta/documentos")
def listar_documentos(perfil: Perfil = Depends(perfil_actual)) -> list[dict[str, Any]]:
    _agente(perfil)
    with sesion_app(perfil.id_actor) as con:
        filas = con.execute("""SELECT d.id_documento,d.tipo,d.titulo,d.sku,v.version,v.vigente,v.huella,
            v.procesado_en,v.proceso FROM documento d LEFT JOIN documento_version v USING(id_documento)
            ORDER BY d.id_documento,v.version DESC""").fetchall()
        return filas


@rutas.get("/ingesta/documentos/{id_documento}")
def detalle_documento(id_documento: str, perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any]:
    _agente(perfil)
    with sesion_app(perfil.id_actor) as con:
        documento = con.execute(
            "SELECT id_documento,tipo,titulo,sku FROM documento WHERE id_documento=%s AND tipo IN ('ficha','politica')",
            (id_documento,),
        ).fetchone()
        if documento is None:
            raise NoEncontrado()
        version = con.execute(
            "SELECT id_version,version,huella,vigente FROM documento_version WHERE id_documento=%s ORDER BY version DESC LIMIT 1",
            (id_documento,),
        ).fetchone()
        if version is None:
            return {"documento": documento, "etapas": ["original"], "paginas": [], "fragmentos": []}
        paginas = con.execute(
            "SELECT numero,imagen,metodo,confianza,texto,detalle FROM pagina WHERE id_version=%s ORDER BY numero",
            (version["id_version"],),
        ).fetchall()
        fragmentos = con.execute(
            "SELECT id_fragmento,pagina,seccion,tema,texto,parametros FROM fragmento WHERE id_version=%s ORDER BY pagina,id_fragmento",
            (version["id_version"],),
        ).fetchall()
        return {
            "documento": documento,
            "version": {key: version[key] for key in ("id_version", "version", "huella", "vigente")},
            "etapas": ["original", "paginas", "extraccion", "fragmentos", "publicacion"],
            "paginas": paginas,
            "fragmentos": fragmentos,
        }


@rutas.post("/ingesta/documentos/{id_documento}/reprocesar")
def reprocesar_documento(id_documento: str, perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any]:
    _agente(perfil)
    if not _procesando.acquire(blocking=False):
        raise ErrorNova(409, "en_proceso", "Ya se está procesando un documento. Espera a que termine.")
    try:
        with sesion_ingesta() as con:
            return procesar_documento(con, id_documento)
    except ValueError as error:
        raise ErrorNova(422, "documento_invalido", str(error)) from error
    finally:
        _procesando.release()


@rutas.get("/ingesta/erp")
def ultimo_lote_erp(perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any] | None:
    _agente(perfil)
    with sesion_app(perfil.id_actor) as con:
        fila = con.execute(
            "SELECT id_lote,origen,corte_origen,cargado_en,conteos FROM lote_carga ORDER BY cargado_en DESC LIMIT 1"
        ).fetchone()
        return fila
