from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn
from uuid import UUID, uuid4

import pymupdf as fitz
from fastapi import APIRouter, Depends
from fastapi.responses import Response

from api.busqueda import Evidencia
from api.nucleo.auditoria import registrar
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import sesion_app
from api.nucleo.errores import ErrorNova, NoEncontrado
from api.nucleo.identidad import Perfil, perfil_actual

rutas = APIRouter()
RAIZ = Path(__file__).resolve().parents[2]


def _leer_imagen(nombre: str) -> bytes | None:
    carpeta = obtener_configuracion().datos_dir / "imagenes"
    ruta = (carpeta / nombre).resolve()
    return ruta.read_bytes() if ruta.is_relative_to(carpeta) and ruta.is_file() else None


def _resaltar(pagina: fitz.Page, texto: str) -> None:
    """Pinta de amarillo, bajo las letras, los párrafos que forman la cláusula citada."""
    buscado = "".join(texto.split())
    for x0, y0, x1, y1, contenido, *_ in pagina.get_text("blocks"):
        parrafo = "".join(contenido.split())
        if len(parrafo) > 20 and (parrafo in buscado or buscado in parrafo):
            pagina.draw_rect(fitz.Rect(x0 - 4, y0 - 3, x1 + 4, y1 + 3), color=None, fill=(1, 0.91, 0.54), overlay=False)


def _conversacion(perfil: Perfil, identificador: UUID) -> tuple[str | None, bool]:
    with sesion_app(perfil.id_actor) as con:
        fila = con.execute(
            "SELECT id_cliente,interlocutor_verificado FROM conversacion WHERE id_conversacion=%s AND id_actor=%s",
            (identificador, perfil.id_actor),
        ).fetchone()
        if fila is None:
            raise NoEncontrado()
        return fila["id_cliente"], fila["interlocutor_verificado"]


def _denegar(perfil: Perfil, cliente: str | None = None) -> NoReturn:
    with sesion_app(perfil.id_actor) as con:
        registrar(
            con,
            uuid4(),
            perfil.id_actor,
            "acceso_denegado_o_inexistente",
            id_cliente=cliente,
            solicitado_por="persona",
            ejecutado_por="sistema",
            recurso="cita",
        )
    raise NoEncontrado()


def _obtener(con: Any, identificador: str) -> tuple[Evidencia, str | None]:
    if identificador.startswith("FRG:"):
        fila = con.execute(
            """SELECT f.id_fragmento,d.tipo,d.titulo,v.version,f.pagina,f.seccion,f.texto,
            f.parametros,p.imagen FROM fragmento f JOIN documento d USING(id_documento)
            JOIN documento_version v USING(id_version) JOIN pagina p ON p.id_version=f.id_version AND p.numero=f.pagina
            WHERE f.id_fragmento=%s AND v.vigente""",
            (identificador[4:],),
        ).fetchone()
        if fila is None:
            raise NoEncontrado()
        evidencia = Evidencia(
            id=identificador,
            tipo=fila["tipo"],
            titulo=fila["titulo"],
            version=fila["version"],
            pagina=fila["pagina"],
            seccion=fila["seccion"],
            texto=fila["texto"],
            parametros=fila["parametros"] or {},
        )
        return evidencia, str(fila["imagen"])
    if identificador.startswith("CLA:"):
        fila = con.execute(
            """SELECT c.id_clausula,t.titulo,t.version,c.pagina,c.numero,c.texto,c.parametros,t.archivo
            FROM clausula c JOIN contrato t USING(id_contrato) WHERE c.id_clausula=%s""",
            (identificador[4:],),
        ).fetchone()
        if fila is None:
            raise NoEncontrado()
        pagina = fila["pagina"]
        evidencia = Evidencia(
            id=identificador,
            tipo="contrato",
            titulo=fila["titulo"],
            version=fila["version"],
            pagina=pagina,
            seccion=fila["numero"],
            texto=fila["texto"],
            parametros=fila["parametros"] or {},
        )
        return evidencia, f"PDF:{fila['archivo']}#{pagina}"
    raise NoEncontrado()


def _abrir(perfil: Perfil, conversacion: UUID, id: str) -> tuple[Evidencia, str | None, str | None]:
    cliente = None
    try:
        cliente, verificado = _conversacion(perfil, conversacion)
        with sesion_app(perfil.id_actor, cliente, verificado) as con:
            return *_obtener(con, id), cliente
    except NoEncontrado:  # se audita con la lectura ya cerrada, para no ocupar dos conexiones a la vez
        _denegar(perfil, cliente)


@rutas.get("/citas/{id}")
def obtener_cita(id: str, conversacion: UUID, perfil: Perfil = Depends(perfil_actual)) -> dict[str, Any]:
    evidencia, _, _ = _abrir(perfil, conversacion, id)
    return {"evidencia": evidencia, "imagen": f"/api/citas/{id}/imagen?conversacion={conversacion}"}


@rutas.get("/citas/{id}/imagen")
def obtener_imagen(id: str, conversacion: UUID, perfil: Perfil = Depends(perfil_actual)) -> Response:
    evidencia, referencia, cliente = _abrir(perfil, conversacion, id)
    if referencia is None:
        _denegar(perfil, cliente)
    if referencia.startswith("PDF:"):
        ruta_relativa, pagina = referencia[4:].rsplit("#", 1)
        ruta = (RAIZ / ruta_relativa).resolve()
        if not ruta.is_relative_to(RAIZ):
            _denegar(perfil, cliente)
        archivo = fitz.open(ruta)
        try:
            hoja = archivo[int(pagina) - 1]
            _resaltar(hoja, evidencia.texto)
            pix = hoja.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            contenido = pix.tobytes("png")
        finally:
            archivo.close()
    else:
        contenido = _leer_imagen(referencia)
        if contenido is None:
            _denegar(perfil, cliente)
    return Response(content=contenido, media_type="image/png")


@rutas.get("/ingesta/documentos/{id_documento}/paginas/{numero}/imagen")
def obtener_imagen_pagina(id_documento: str, numero: int, perfil: Perfil = Depends(perfil_actual)) -> Response:
    if perfil.rol != "agente":
        raise ErrorNova(403, "sin_permiso", "Solo disponible para agentes.")
    with sesion_app(perfil.id_actor) as con:
        fila = con.execute(
            """SELECT p.imagen FROM pagina p
            JOIN documento_version v USING(id_version) JOIN documento d USING(id_documento)
            WHERE d.id_documento=%s AND d.tipo IN ('ficha','politica') AND v.vigente AND p.numero=%s""",
            (id_documento, numero),
        ).fetchone()
    if fila is None:
        raise NoEncontrado()
    contenido = _leer_imagen(str(fila["imagen"]))
    if contenido is None:
        raise NoEncontrado()
    return Response(content=contenido, media_type="image/png")
