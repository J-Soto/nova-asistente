from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Iterator
from uuid import UUID, uuid4

from openai import RateLimitError

from api.asistente import herramientas, instrucciones, sin_ia
from api.asistente.cierre import (
    ELEGIR,
    FALTA_CLIENTE,
    OTRO_CLIENTE,
    SALUDO,
    UN_PEDIDO,
    VAGA,
    VERIFICAR,
    cerrar,
    con_guion,
    es_saludo,
    es_vaga,
    pedidos_en,
    pide_caso,
    pide_contrato,
    pide_persona,
    reporta_dano,
    tema_de,
    temas_en,
)
from api.asistente.citas import conclusion_calculada, verificar
from api.asistente.nombres import patron, restaurar
from api.busqueda import Evidencia
from api.nucleo.auditoria import registrar
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import conexion_admin, sesion_app
from api.nucleo.errores import ErrorNova, NoEncontrado

logger = logging.getLogger(__name__)
VERSION_INSTRUCCIONES = instrucciones.VERSION


@dataclass
class EstadoTurno:
    evidencias: list[Evidencia] = field(default_factory=list)
    regla: dict[str, Any] | None = None
    borrador: dict[str, Any] | None = None
    candidatos: list[dict[str, Any]] = field(default_factory=list)
    pasos: list[dict[str, Any]] = field(default_factory=list)


def _json_obj(valor: Any) -> dict[str, Any]:
    return json.loads(valor) if isinstance(valor, str) else valor or {}


def _contexto(con: Any, id_conversacion: UUID, actor: str) -> dict[str, Any]:
    fila = con.execute(
        """SELECT id_conversacion,id_actor,id_cliente,interlocutor_verificado,creada_en
        FROM conversacion WHERE id_conversacion=%s AND id_actor=%s""",
        (id_conversacion, actor),
    ).fetchone()
    if fila is None:
        raise NoEncontrado()
    historial = con.execute(
        """SELECT pregunta,respuesta FROM turno WHERE id_conversacion=%s
        ORDER BY creado_en DESC,id_turno DESC LIMIT 4""",
        (id_conversacion,),
    ).fetchall()
    visibles = con.execute("SELECT id_cliente,razon_social FROM cliente ORDER BY length(razon_social) DESC").fetchall()
    return {
        **fila,
        "clientes_visibles": [(item["razon_social"], item["id_cliente"]) for item in visibles],
        "historial": list(reversed(historial)),
    }


def cargar_contexto(id_actor: str, id_conversacion: UUID) -> dict[str, Any]:
    with sesion_app(id_actor) as con:
        return _contexto(con, id_conversacion, id_actor)


_en_curso: Counter[str] = Counter()
_cerrojo = Lock()


@contextmanager
def reservar_turno(id_actor: str) -> Iterator[None]:
    """Cuenta también las consultas que aún no terminan: si no, varias a la vez pasarían el límite."""
    cfg = obtener_configuracion()
    with _cerrojo:
        with sesion_app(id_actor) as con:
            fila = con.execute(
                "SELECT count(*) AS minuto FROM turno WHERE id_actor=%s AND creado_en >= now() - interval '1 minute'",
                (id_actor,),
            ).fetchone()
        with conexion_admin().connection() as con:  # el cupo del modelo es uno solo para todos los perfiles
            total = con.execute(
                """SELECT count(*) AS n FROM turno WHERE creado_en >= date_trunc('day', now() AT TIME ZONE 'America/Mexico_City')
                AT TIME ZONE 'America/Mexico_City'"""
            ).fetchone()["n"]
        if (
            fila["minuto"] + _en_curso[id_actor] >= cfg.limite_turnos_minuto
            or total + sum(_en_curso.values()) >= cfg.limite_turnos_dia
        ):
            raise ErrorNova(429, "limite_turnos", "Se alcanzó el límite de consultas.")
        _en_curso[id_actor] += 1
    try:
        yield
    finally:
        with _cerrojo:
            _en_curso[id_actor] -= 1


_DATOS_PERSONALES = (
    (re.compile(r"[\w.+-]+@(?:[\w-]+\.)+[\w-]{2,}"), "[correo]"),
    (re.compile(r"\b[A-ZÑ&]{4}-?\d{6}-?[A-Z]{6}-?[A-Z\d]{2}\b", re.I), "[CURP]"),
    (re.compile(r"\b[A-ZÑ&]{3,4}-?\d{6}-?[A-Z\d]{3}\b", re.I), "[RFC]"),
    (re.compile(r"(?<![\w-])\d(?:[ -]?\d){13,18}(?!\w)"), "[número]"),
    (re.compile(r"(?<!\w)\+?\(?\d(?:[\s().-]{0,3}\d){9,12}(?!\w)"), "[teléfono]"),
)


def _marca(etiqueta: str, valor: str, ocultos: dict[str, str]) -> str:
    """«[correo]», y «[correo B]» si hay otro distinto. Se recuerda solo durante el turno."""
    iguales = [m for m in ocultos if m.startswith(etiqueta[:-1])]
    marca = next((m for m in iguales if ocultos[m] == valor), None)
    if marca is None:
        marca = etiqueta if not iguales else f"{etiqueta[:-1]} {chr(65 + len(iguales))}]"
        ocultos[marca] = valor
    return marca


def _ocultar(texto: str, conversacion: dict[str, Any]) -> str:
    salida, ocultos = texto, conversacion.setdefault("ocultos", {})
    for buscado, etiqueta in _DATOS_PERSONALES:
        salida = buscado.sub(lambda m, etiqueta=etiqueta: _marca(etiqueta, m.group(0), ocultos), salida)
    for nombre, identificador in conversacion["clientes_visibles"]:
        reemplazo = "CLIENTE_ACTIVO" if identificador == conversacion["id_cliente"] else "OTRO_CLIENTE"
        salida = patron(nombre).sub(reemplazo, salida)
    return salida


def _contenido_respuesta(fila: dict[str, Any], conversacion: dict[str, Any]) -> str:
    respuesta = _json_obj(fila["respuesta"])
    afirmaciones = respuesta.get("afirmaciones", [])
    texto = " ".join(str(item.get("texto", "")) for item in afirmaciones)
    return _ocultar(texto, conversacion) or "No se ofrecieron afirmaciones."


def _mensajes(texto: str, conversacion: dict[str, Any]) -> list[dict[str, Any]]:
    sistema = instrucciones.sistema(bool(conversacion["id_cliente"]), conversacion["interlocutor_verificado"])
    mensajes: list[dict[str, Any]] = [{"role": "system", "content": sistema}]
    for fila in conversacion["historial"]:
        mensajes.append({"role": "user", "content": _ocultar(fila["pregunta"], conversacion)})
        mensajes.append(
            {
                "role": "assistant",
                "content": _contenido_respuesta(fila, conversacion),
            }
        )
    mensajes.append({"role": "user", "content": _ocultar(texto, conversacion)})
    return mensajes


def _agregar_evidencias(estado: EstadoTurno, nuevas: list[Evidencia]) -> None:
    recalculadas = {e.id for e in nuevas if e.tipo == "regla"}
    estado.evidencias = [e for e in estado.evidencias if e.id not in recalculadas]
    ids = {e.id for e in estado.evidencias}
    estado.evidencias.extend(e for e in nuevas if e.id not in ids)


def _ejecutar_herramienta(
    nombre: str,
    args: dict[str, Any],
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    residencia: str,
    estado: EstadoTurno,
    solo_texto: bool = False,
    solicitado_por: str = "ia",
) -> dict[str, Any]:
    args = herramientas.sin_vacios(args)
    resultado, ms = herramientas.ejecutar(
        nombre, args, actor, conversacion, traza, residencia, solo_texto, solicitado_por
    )
    _agregar_evidencias(estado, resultado.evidencias)
    estado.regla = resultado.regla or estado.regla
    estado.borrador = resultado.para_pantalla.get("borrador", estado.borrador)
    estado.candidatos = resultado.para_pantalla.get("candidatos", estado.candidatos)
    estado.pasos.append({"herramienta": nombre, "argumentos": args, "resultado": resultado.para_pantalla, "ms": ms})
    return resultado.para_modelo


def _otro_cliente(texto: str, conversacion: dict[str, Any]) -> str | None:
    return next(
        (
            nombre
            for nombre, identificador in conversacion["clientes_visibles"]
            if identificador != conversacion["id_cliente"]
            and (patron(nombre).search(texto) or re.search(rf"\b{re.escape(identificador)}\b", texto, re.I))
        ),
        None,
    )


def _respuesta_otro_cliente(
    nombre: str,
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    id_turno: str,
    estado: EstadoTurno,
    inicio: float,
) -> dict[str, Any]:
    _ejecutar_herramienta(
        "buscar_candidatos_cliente",
        {"texto": nombre},
        actor,
        conversacion,
        traza,
        obtener_configuracion().residencia,
        estado,
        solo_texto=True,
        solicitado_por="sistema",
    )
    salida = _respuesta_base(traza, id_turno)
    salida.update(
        tipo="aclaracion",
        modo="sin_ia",
        motivo_modo="cliente_nombrado",
        aclaracion=OTRO_CLIENTE if conversacion["id_cliente"] else ELEGIR,
        candidatos=estado.candidatos,
        pasos=estado.pasos,
        ms=int((time.monotonic() - inicio) * 1000),
    )
    return salida


def _respuesta_fija(
    evento: str,
    tipo: str,
    motivo: str,
    aclaracion: str,
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    id_turno: str,
    inicio: float,
) -> dict[str, Any]:
    with sesion_app(actor, conversacion["id_cliente"]) as con:
        registrar(
            con,
            traza,
            actor,
            evento,
            id_cliente=conversacion["id_cliente"],
            solicitado_por="persona",
            ejecutado_por="sistema",
        )
    salida = _respuesta_base(traza, id_turno)
    salida.update(
        tipo=tipo,
        modo="sin_ia",
        motivo_modo=motivo,
        aclaracion=aclaracion,
        ms=int((time.monotonic() - inicio) * 1000),
    )
    return salida


def _respuesta_base(traza: UUID, id_turno: str) -> dict[str, Any]:
    return {
        "id_turno": id_turno,
        "traza": str(traza),
        "tipo": "sin_evidencia",
        "modo": "ia",
        "motivo_modo": None,
        "afirmaciones": [],
        "aclaracion": None,
        "evidencias": [],
        "regla": None,
        "borrador": None,
        "candidatos": [],
        "pasos": [],
        "descartadas": 0,
        "tokens": {"entrada": 0, "salida": 0},
        "ms": 0,
    }


def _respuesta_sin_ia(
    texto: str,
    motivo: str,
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    id_turno: str,
    estado: EstadoTurno,
    inicio: float,
) -> dict[str, Any]:
    def ejecutar(nombre: str, args: dict[str, Any]) -> herramientas.Ejecucion:
        _ejecutar_herramienta(
            nombre,
            args,
            actor,
            conversacion,
            traza,
            obtener_configuracion().residencia,
            estado,
            solo_texto=True,
            solicitado_por="sistema",
        )
        resultado = estado.pasos[-1]["resultado"]
        propias = [Evidencia(**e) for e in resultado.get("evidencias", [])]  # no lo que dejó a medias el modelo
        return herramientas.Ejecucion({"ok": True}, resultado, propias, resultado.get("regla"))

    salida = sin_ia.responder(texto, motivo, conversacion, traza, id_turno, ejecutar)
    salida.update(
        evidencias=[e.model_dump() for e in estado.evidencias],
        borrador=estado.borrador,
        candidatos=estado.candidatos,
        pasos=estado.pasos,
        ms=int((time.monotonic() - inicio) * 1000),
    )
    return salida


def _auditar_modelo_caido(actor: str, conversacion: dict[str, Any], traza: UUID, error: Exception) -> None:
    with sesion_app(actor, conversacion["id_cliente"]) as con:
        registrar(
            con,
            traza,
            actor,
            "modelo_no_disponible",
            id_cliente=conversacion["id_cliente"],
            solicitado_por="sistema",
            ejecutado_por="sistema",
            causa=type(error).__name__,
        )


def _otro_pedido(args: dict[str, Any], estado: EstadoTurno) -> bool:
    """La tarjeta muestra una sola regla: dos pedidos en un turno mezclarían sus plazos."""
    pedido = herramientas.sin_vacios(args).get("id_pedido")
    vistos = {p["argumentos"].get("id_pedido") for p in estado.pasos if p["herramienta"] == "consultar_condiciones"} - {
        None
    }
    return bool(pedido and vistos and pedido not in vistos)


def _calcular_si_falta(
    texto: str,
    conversacion: dict[str, Any],
    estado: EstadoTurno,
    afirmaciones: list[dict[str, Any]],
    ejecutar: Any,
) -> list[dict[str, Any]] | None:
    """Calcula el plazo aplicable si falta verificar la política frente al contrato."""
    pedidos = pedidos_en(texto)
    tema = "aviso_dano" if reporta_dano(texto) and pedidos else tema_de(texto)
    if (
        not tema
        or estado.regla
        or estado.borrador
        or len(pedidos) > 1
        or pide_caso(texto)
        or not conversacion["id_cliente"]
        or not conversacion["interlocutor_verificado"]
    ):
        return None
    generales = {e.id for e in estado.evidencias if e.tipo == "politica" and e.parametros.get("plazo") is not None}
    propias = [a for a in afirmaciones if not generales & set(a["citas"])]
    if not pedidos and len(propias) == len(afirmaciones):
        return None
    ejecutar("consultar_condiciones", {"tema": tema, "id_pedido": pedidos[0] if pedidos else None})
    return conclusion_calculada(estado.regla, estado.evidencias) + propias


def _modelo(
    texto: str,
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    estado: EstadoTurno,
    inicio: float,
) -> dict[str, Any]:
    cfg = obtener_configuracion()
    if cfg.modelo_proveedor == "falso":
        from api.modelo.falso import conversar
    else:
        from api.modelo.chat import conversar

    def ejecutar(nombre: str, args: dict[str, Any]) -> dict[str, Any]:
        if nombre == "proponer_caso" and (estado.borrador or not pide_caso(texto)):
            motivo = "ya_preparado" if estado.borrador else "no_solicitado"
            estado.pasos.append({"herramienta": nombre, "argumentos": args, "resultado": {"error": motivo}, "ms": 0})
            return {"error": motivo}
        if nombre == "derivar" and not estado.pasos and not pide_persona(texto):
            estado.pasos.append(
                {"herramienta": nombre, "argumentos": args, "resultado": {"error": "busca_primero"}, "ms": 0}
            )
            return {"error": "busca_primero"}
        if nombre == "consultar_condiciones" and reporta_dano(texto) and len(pedidos_en(texto)) == 1:
            args = {"tema": "aviso_dano", "id_pedido": pedidos_en(texto)[0]}
        elif nombre == "consultar_condiciones" and reporta_dano(texto):
            estado.pasos.append(
                {"herramienta": nombre, "argumentos": args, "resultado": {"error": "usa_buscar_documentos"}, "ms": 0}
            )
            return {"error": "usa_buscar_documentos"}
        elif nombre == "consultar_condiciones" and len(temas_en(texto)) == 1:
            args = {**args, "tema": next(iter(temas_en(texto)))}  # Devolución y garantía tienen plazos distintos.
        if (
            nombre == "consultar_condiciones"
            and len(pedidos_en(texto)) == 1
            and not herramientas.sin_vacios(args).get("id_pedido")
        ):
            args = {
                **args,
                "id_pedido": pedidos_en(texto)[0],
            }  # El cálculo requiere el pedido para comprobar la fecha de entrega.
        if nombre == "consultar_condiciones" and _otro_pedido(args, estado):
            estado.pasos.append(
                {"herramienta": nombre, "argumentos": args, "resultado": {"error": "un_pedido_a_la_vez"}, "ms": 0}
            )
            return {"error": "un_pedido_a_la_vez"}
        return _ejecutar_herramienta(nombre, args, actor, conversacion, traza, cfg.residencia, estado)

    datos, tokens_in, tokens_out, _ = conversar(
        _mensajes(texto, conversacion),
        herramientas.HERRAMIENTAS,
        ejecutar,
    )
    afirmaciones, descartadas = verificar(datos.get("afirmaciones", []), estado.evidencias, estado.regla)
    por_codigo = estado.regla and (estado.regla.get("por_frio") or estado.regla.get("aviso_dano"))
    if por_codigo:
        afirmaciones = conclusion_calculada(estado.regla, estado.evidencias)
    elif descartadas:
        afirmaciones = conclusion_calculada(estado.regla, estado.evidencias) + afirmaciones
    calculadas = _calcular_si_falta(
        texto,
        conversacion,
        estado,
        afirmaciones,
        lambda n, a: _ejecutar_herramienta(
            n, a, actor, conversacion, traza, cfg.residencia, estado, solicitado_por="sistema"
        ),
    )
    if calculadas is not None:
        afirmaciones, por_codigo = calculadas, True
    if any(p["resultado"].get("error") == "producto_no_coincide" for p in estado.pasos):
        afirmaciones, estado.regla = [], None
    afirmaciones = [{**item, "texto": restaurar(item["texto"], conversacion)} for item in afirmaciones]
    tipo, aclaracion = cerrar(
        "respuesta" if por_codigo and afirmaciones else datos.get("tipo", "sin_evidencia"),
        datos.get("aclaracion"),
        afirmaciones,
        estado.pasos,
        estado.regla,
        estado.borrador,
        estado.candidatos,
    )
    activo = conversacion["id_cliente"]
    if activo and any(c["id_cliente"] != activo for c in estado.candidatos):
        tipo, aclaracion, afirmaciones = "aclaracion", OTRO_CLIENTE, []
        estado.regla, estado.evidencias = None, []
    if tipo == "sin_evidencia":
        afirmaciones = []
        if estado.regla and estado.regla.get("dentro_del_plazo") is None:
            estado.regla = None  # un plazo general se leería como la respuesta que no se encontró
    salida = _respuesta_base(traza, str(uuid4()))
    salida.update(
        tipo=tipo,
        afirmaciones=afirmaciones,
        aclaracion=aclaracion,
        evidencias=[e.model_dump() for e in estado.evidencias],
        regla=estado.regla,
        borrador=estado.borrador,
        candidatos=estado.candidatos,
        pasos=estado.pasos,
        descartadas=descartadas,
        tokens={"entrada": tokens_in, "salida": tokens_out},
        ms=int((time.monotonic() - inicio) * 1000),
    )
    return salida


def procesar_turno(id_actor: str, conversacion: dict[str, Any], texto: str) -> dict[str, Any]:
    inicio = time.monotonic()
    texto = con_guion(texto)
    traza, id_turno = uuid4(), str(uuid4())
    cfg = obtener_configuracion()
    estado = EstadoTurno()
    conversacion = {**conversacion, "pregunta": texto, "ocultos": {}}
    if sin_ia.requiere_derivacion(texto):  # la seguridad de una persona va antes que cualquier otra regla
        return _respuesta_sin_ia(texto, "regla_de_seguridad", id_actor, conversacion, traza, id_turno, estado, inicio)
    otro = _otro_cliente(texto, conversacion)
    if otro:
        return _respuesta_otro_cliente(otro, id_actor, conversacion, traza, id_turno, estado, inicio)
    if conversacion["id_cliente"] and not conversacion["interlocutor_verificado"] and pide_contrato(texto):
        return _respuesta_fija(
            "contrato_sin_verificar",
            "bloqueo",
            "falta_verificar",
            VERIFICAR,
            id_actor,
            conversacion,
            traza,
            id_turno,
            inicio,
        )
    fija = (
        ("pedido_sin_cliente", "falta_cliente", FALTA_CLIENTE)
        if pedidos_en(texto) and not conversacion["id_cliente"]
        else ("saludo", "saludo", SALUDO)
        if es_saludo(texto)
        else ("consulta_vaga", "consulta_vaga", VAGA)
        if es_vaga(texto)
        else None
    )
    if fija:
        evento, motivo_fijo, mensaje = fija
        return _respuesta_fija(
            evento, "aclaracion", motivo_fijo, mensaje, id_actor, conversacion, traza, id_turno, inicio
        )
    if len(pedidos_en(texto)) > 1 and tema_de(texto):
        return _respuesta_fija(
            "varios_pedidos",
            "aclaracion",
            "un_pedido_a_la_vez",
            UN_PEDIDO,
            id_actor,
            conversacion,
            traza,
            id_turno,
            inicio,
        )
    motivo = cfg.motivo_sin_ia
    if not motivo and sin_ia.es_solo_pedido(texto):
        motivo = "pedido_por_numero"
    if motivo:
        return _respuesta_sin_ia(texto, motivo, id_actor, conversacion, traza, id_turno, estado, inicio)
    try:
        respuesta = _modelo(texto, id_actor, conversacion, traza, estado, inicio)
        respuesta["id_turno"] = id_turno
        return respuesta
    except Exception as error:
        logger.exception("No se pudo completar el turno con el modelo")
        _auditar_modelo_caido(id_actor, conversacion, traza, error)
        motivo = "limite_del_modelo" if isinstance(error, RateLimitError) else "modelo_no_disponible"
        return _respuesta_sin_ia(texto, motivo, id_actor, conversacion, traza, id_turno, estado, inicio)


def guardar_turno(id_actor: str, conversacion: dict[str, Any], texto: str, respuesta: dict[str, Any]) -> None:
    cfg = obtener_configuracion()
    modelo = cfg.modelo_nombre if cfg.modelo_externo or cfg.modelo_proveedor == "local" else cfg.modelo_proveedor
    with sesion_app(id_actor, conversacion["id_cliente"]) as con:
        con.execute(
            """INSERT INTO turno(id_turno,id_conversacion,id_actor,traza,pregunta,respuesta)
            VALUES(%s,%s,%s,%s,%s,%s)""",
            (
                respuesta["id_turno"],
                conversacion["id_conversacion"],
                id_actor,
                respuesta["traza"],
                texto,
                json.dumps(respuesta, ensure_ascii=False, default=str),
            ),
        )
        registrar(
            con,
            UUID(respuesta["traza"]),
            id_actor,
            "turno_asistente",
            id_cliente=conversacion["id_cliente"],
            solicitado_por="persona",
            ejecutado_por="sistema",
            proveedor=cfg.modelo_proveedor,
            modelo=modelo,
            version_instrucciones=VERSION_INSTRUCCIONES,
            modo=respuesta["modo"],
            motivo_modo=respuesta["motivo_modo"],
            tipo=respuesta["tipo"],
            evidencias=[{"id": item["id"], "version": item.get("version")} for item in respuesta["evidencias"]],
            afirmaciones_aceptadas=respuesta["afirmaciones"],
            descartadas=respuesta["descartadas"],
            tokens=respuesta["tokens"],
        )
