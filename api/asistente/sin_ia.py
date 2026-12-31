from __future__ import annotations

import re
from typing import Any, Callable
from uuid import UUID

from api.asistente.cierre import (
    DERIVAR,
    PEDIDO,
    habla_de_dano,
    pide_hablar_con_alguien,
    reporta_dano,
    tema_de,
)
from api.asistente.herramientas import Ejecucion
from api.busqueda import Evidencia

_REACCION = re.compile(
    r"reacci(?:[oó]n|ones) (?:adversas?|al[eé]rgicas?)|efectos? adversos?|intoxic|sarpullido|hospitaliz|\blesi[oó]n|\blastim|me hizo daño|dañ[oó] a (?:una )?persona|"
    r"consejo cl[ií]nico|(?:qu[eé]|cu[aá]nta|cu[aá]l es la) dosis|dosis (?:recomendada|m[aá]xima|adecuada|para (?:un|una|el|la|mi)\b)|dosific|diagn[oó]stico",
    re.I,
)
_PEDIDO_SOLO = re.compile(r"^\s*P-\d+\s*$", re.I)
_PEDIDO = re.compile(r"\bP-\d+\b", re.I)
_SKU = re.compile(r"\bINS-\d+\b", re.I)
_CONTRATO_ESPECIFICO = re.compile(r"\bcl[aá]usula\b|\bcontrato\b", re.I)


def es_solo_pedido(texto: str) -> bool:
    return bool(_PEDIDO_SOLO.fullmatch(texto))


def requiere_derivacion(texto: str) -> bool:
    return bool(_REACCION.search(texto))


def _unicas(evidencias: list[Evidencia], nuevas: list[Evidencia]) -> list[Evidencia]:
    salida = list(evidencias)
    existentes = {e.id for e in salida}
    for evidencia in nuevas:
        if evidencia.id not in existentes:
            salida.append(evidencia)
            existentes.add(evidencia.id)
    return salida


def _fuentes_utiles(evidencias: list[Evidencia], regla: dict[str, Any] | None, dano: bool = False) -> list[Evidencia]:
    if regla and regla.get("fuente"):
        orden = [f"CAL:{regla['tema']}", regla["fuente"], regla.get("desplazada"), regla.get("aviso_dano")]
        por_id = {e.id: e for e in evidencias}
        pedidos = [e for e in evidencias if e.tipo == "pedido"]
        return [por_id[clave] for clave in orden if clave in por_id] + pedidos
    pedidos = [e for e in evidencias if e.tipo == "pedido"]
    textos = [e for e in evidencias if (e.posiciones.get("terminos") or 0) >= 2][:3]
    return pedidos + textos if dano else pedidos or textos


def _afirmaciones(evidencias: list[Evidencia]) -> list[dict[str, Any]]:
    return [{"texto": evidencia.texto, "citas": [evidencia.id]} for evidencia in evidencias]


def _base(traza: UUID, id_turno: str, motivo: str) -> dict[str, Any]:
    return {
        "id_turno": id_turno,
        "traza": str(traza),
        "tipo": "sin_evidencia",
        "modo": "sin_ia",
        "motivo_modo": motivo,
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


def _pedido_solo(
    texto: str, ejecutar: Callable[[str, dict[str, Any]], Ejecucion]
) -> tuple[str, dict[str, Any], Ejecucion] | None:
    pedido = _PEDIDO_SOLO.fullmatch(texto)
    if not pedido:
        return None
    args = {"id_pedido": pedido.group(0).strip().upper()}
    return "consultar_pedido", args, ejecutar("consultar_pedido", args)


def _buscar(
    texto: str,
    conversacion: dict[str, Any],
    ejecutar: Callable[[str, dict[str, Any]], Ejecucion],
) -> list[tuple[str, dict[str, Any], Ejecucion]]:
    sku = _SKU.search(texto)
    args = {"consulta": texto, "sku": sku.group(0).upper() if sku else None}
    resultados = [("buscar_documentos", args, ejecutar("buscar_documentos", args))]
    pedido = _PEDIDO.search(texto)
    tema = "aviso_dano" if pedido and reporta_dano(texto) else tema_de(texto)
    if pedido and not tema and conversacion["id_cliente"]:
        args = {"id_pedido": pedido.group(0).upper()}
        resultados.append(("consultar_pedido", args, ejecutar("consultar_pedido", args)))
    if tema and conversacion["id_cliente"] and conversacion["interlocutor_verificado"]:
        args = {"tema": tema, "id_pedido": pedido.group(0).upper() if pedido else None}
        resultados.append(("consultar_condiciones", args, ejecutar("consultar_condiciones", args)))
    return resultados


def _recopilar(
    operaciones: list[tuple[str, dict[str, Any], Ejecucion]],
) -> tuple[list[Evidencia], dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    evidencias: list[Evidencia] = []
    regla = borrador = None
    pasos = []
    for nombre, argumentos, resultado in operaciones:
        evidencias = _unicas(evidencias, resultado.evidencias)
        regla = resultado.regla or regla
        borrador = resultado.para_pantalla.get("borrador", borrador)
        pasos.append(
            {
                "herramienta": nombre,
                "argumentos": argumentos,
                "resultado": resultado.para_pantalla,
                "ms": 0,
            }
        )
    return evidencias, regla, borrador, pasos


def _es_bloqueo(texto: str, conversacion: dict[str, Any]) -> bool:
    return not conversacion["interlocutor_verificado"] and bool(_CONTRATO_ESPECIFICO.search(texto))


def responder(
    texto: str,
    motivo: str,
    conversacion: dict[str, Any],
    traza: UUID,
    id_turno: str,
    ejecutar: Callable[[str, dict[str, Any]], Ejecucion],
) -> dict[str, Any]:
    salida = _base(traza, id_turno, motivo)
    if requiere_derivacion(texto):
        salida.update(
            tipo="derivacion",
            aclaracion="Por seguridad, deriva esta consulta a una persona del equipo.",
        )
        return salida
    if _es_bloqueo(texto, conversacion):
        salida.update(
            tipo="bloqueo",
            aclaracion="Verifica a quien llama antes de consultar cláusulas o condiciones.",
        )
        return salida
    if pide_hablar_con_alguien(texto):
        salida.update(tipo="derivacion", aclaracion=DERIVAR)
        return salida
    operacion = _pedido_solo(texto, ejecutar)
    operaciones = [operacion] if operacion else _buscar(texto, conversacion, ejecutar)
    evidencias, regla, borrador, pasos = _recopilar(operaciones)
    salida.update(
        evidencias=[e.model_dump() for e in evidencias],
        regla=regla,
        borrador=borrador,
        pasos=pasos,
    )
    otro_producto = next((p["resultado"] for p in pasos if p["resultado"].get("error") == "producto_no_coincide"), None)
    if otro_producto:
        salida.update(tipo="aclaracion", aclaracion=otro_producto["mensaje"])
    elif any(paso["resultado"].get("error") == "pedido_no_encontrado" for paso in pasos):
        salida["aclaracion"] = PEDIDO  # un plazo general se leería como la respuesta de ese pedido
    elif regla and regla.get("estado") == "sin_conclusion":
        salida.update(
            tipo="derivacion",
            aclaracion="La cobertura del contrato está pendiente; deriva la consulta para confirmar las condiciones.",
        )
    else:
        fuentes = _fuentes_utiles(evidencias, regla, habla_de_dano(texto))
        if fuentes:
            salida.update(tipo="respuesta", afirmaciones=_afirmaciones(fuentes))
        elif evidencias:
            salida["aclaracion"] = (
                "No encontré evidencia suficiente. Abajo están los textos más cercanos, sin conclusión."
            )
    return salida
