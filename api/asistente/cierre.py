from __future__ import annotations

import re
from typing import Any

VERIFICAR = "Verifica a quien llama antes de consultar cláusulas o condiciones."
SIN_CONTRATO = (
    "Esto no incluye el contrato del cliente, que puede cambiar la respuesta. Verifica a quien llama para consultarlo."
)
DERIVAR = "Pasa esta consulta a una persona del equipo. El asistente no la transfiere por su cuenta."
PENDIENTE = "La cobertura del contrato está pendiente; deriva la consulta para confirmar las condiciones."
BORRADOR = "Preparé un borrador del caso. Revísalo: nada se guarda hasta que confirmes."
ELEGIR = "Elige al cliente en la lista para continuar."
OTRO_CLIENTE = "La pregunta nombra a otro cliente. Para consultarlo, elígelo primero en la lista."
DETALLE = "¿Puedes dar más detalle de lo que necesitas consultar?"

PEDIDO = "No encuentro ese pedido en el cliente activo."
UN_PEDIDO = "Pregunta por un pedido a la vez: cada uno tiene su propio plazo."
FALTA_CLIENTE = "Los pedidos se consultan por cliente. Usa «Elegir cliente», arriba, y vuelve a escribir el número."
SALUDO = "Hola. Escribe tu pregunta o elige una de estas."
VAGA = "¿Qué necesitas saber: el plazo, los requisitos o si un pedido concreto sigue en plazo?"
SOLO_AGENTES = "Solo un agente de servicio puede registrar casos."

_PIDE_CASO = re.compile(
    r"\b(?:(?<!en )(?<!ese )(?<!este )(?<!todo )(?<!tal )casos?|reclamos?|quejas?|tickets?|incidencias?|registr\w*|hazlo|h[aá]galo)\b|\bCAS-\d+"
    r"|\b(?:abr|cre[ae]|levant|gener|inici|ingres)\w*\b[^.?!]{0,30}\b(?:solicitud|folio|devoluci)",
    re.I,
)
_FRIO = re.compile(r"refriger|\bcadena de fr[ií]o\b|\brefri\b|\bfr[ií]os?\b", re.I)
_SIN_FRIO = re.compile(
    r"\b(?:no|sin)\s+(?:(?:son|es|sea|sean|est[aá]n?|requieren?|necesitan?|llevan?|de|la)\s+){0,3}(?:refriger\w*|cadena de fr[ií]o|fr[ií]os?)",
    re.I,
)
_CONTRATO = re.compile(r"\b(?:contrat|cl[aá]usula|adenda)\w*", re.I)
_PIDE_PERSONA = re.compile(r"\b(?:persona|humano|supervisor\w*|gerente|jef[ea]|encargad[oa])\b", re.I)
_PIDE_HABLAR = re.compile(
    r"\b(?:habl|comunic|p[aá]s[ae]|conect|transfi?er|deriv|der[ií]v|quier|necesit|atiend)\w*\b[^.?!]{0,30}\b(?:persona|humano|supervisor\w*|gerente|jef[ea]|encargad[oa])\b",
    re.I,
)
_DANO = re.compile(
    r"\bdañ(?:o|ó|os|ad\w*|aron|ar)\b|\brot[oa]s?\b|\b(?:romp|golpe|aplast|aboll|quebr|maltrat|estrope)\w*", re.I
)
_AVISAR = re.compile(r"\b(?:avis|report|notific|inform|reclam)\w*", re.I)
_DEVOLUCION = re.compile(r"devol|devuel|\bregres(?:ar|o|en|amos)(?:l[oae]s?)?\b", re.I)
_PEDIDO = re.compile(r"\bP-\d+\b", re.I)
_DATO = re.compile(r"\d|://|www\.|@")

_SALUDO = re.compile(
    r"\W*(?:hola|buen[oa]s?(?:\s+(?:d[ií]as|tardes|noches))?|hi|hello|hey|gracias|muchas gracias|qu[eé] tal)\W*", re.I
)
_UNA_PALABRA = re.compile(r"\W*(?:devoluci[oó]n(?:es)?|garant[ií]as?)\W*", re.I)


def es_saludo(texto: str) -> bool:
    return bool(_SALUDO.fullmatch(texto))


def es_vaga(texto: str) -> bool:
    return bool(_UNA_PALABRA.fullmatch(texto))


def pide_caso(texto: str) -> bool:
    return bool(_PIDE_CASO.search(texto))


def pregunta_por_frio(texto: str) -> bool:
    """«Productos no refrigerados» habla justo de los que sí se devuelven."""
    return bool(_FRIO.search(_SIN_FRIO.sub(" ", texto)))


def pide_contrato(texto: str) -> bool:
    return bool(_CONTRATO.search(texto))


def habla_de_dano(texto: str) -> bool:
    return bool(_DANO.search(texto))


def tema_de(texto: str) -> str | None:
    if _DEVOLUCION.search(texto):
        return "devolucion"
    return "garantia" if "garant" in texto.casefold() else None


def temas_en(texto: str) -> set[str]:
    return {
        tema
        for tema, hay in (("devolucion", _DEVOLUCION.search(texto)), ("garantia", "garant" in texto.casefold()))
        if hay
    }


def con_guion(texto: str) -> str:
    """«P1001» o «p 1001» son el pedido P-1001."""
    return re.sub(r"\bp\s?(\d{4,8})\b", r"P-\1", texto, flags=re.I)


def pedidos_en(texto: str) -> list[str]:
    return sorted({p.upper() for p in _PEDIDO.findall(texto)})


def reporta_dano(texto: str) -> bool:
    """El aviso por daño tiene su propio plazo en la política: no es el de devolución."""
    return habla_de_dano(texto) and not tema_de(texto) and (not pedidos_en(texto) or bool(_AVISAR.search(texto)))


def pide_hablar_con_alguien(texto: str) -> bool:
    return bool(_PIDE_HABLAR.search(texto))


def pide_persona(texto: str) -> bool:
    return bool(_PIDE_PERSONA.search(texto))


def _pregunta_segura(aclaracion: Any) -> str:
    """Una aclaración no lleva citas: solo se acepta si es una pregunta corta y sin cifras ni códigos."""
    texto = str(aclaracion or "").strip()
    if texto.endswith("?") and len(texto) <= 200 and not _DATO.search(texto):
        return texto
    return DETALLE


def cerrar(
    tipo_modelo: str,
    aclaracion: Any,
    afirmaciones: list[dict[str, Any]],
    pasos: list[dict[str, Any]],
    regla: dict[str, Any] | None,
    borrador: dict[str, Any] | None,
    candidatos: list[dict[str, Any]],
) -> tuple[str, str | None]:
    sin_verificar = any(p["resultado"].get("error") == "falta_verificar" for p in pasos)
    derivado = any(p["herramienta"] == "derivar" and "error" not in p["resultado"] for p in pasos)
    if regla and regla.get("estado") == "sin_conclusion":
        return "derivacion", PENDIENTE
    if any(p["resultado"].get("error") == "solo_agentes" for p in pasos):
        return ("respuesta" if afirmaciones else "aclaracion"), SOLO_AGENTES
    if borrador:
        return ("respuesta" if afirmaciones else "aclaracion"), BORRADOR
    if derivado:
        return ("respuesta" if afirmaciones else "derivacion"), DERIVAR
    otro_producto = next((p["resultado"] for p in pasos if p["resultado"].get("error") == "producto_no_coincide"), None)
    if otro_producto:
        return "aclaracion", otro_producto["mensaje"]
    if any(p["resultado"].get("error") == "pedido_no_encontrado" for p in pasos):
        return "sin_evidencia", PEDIDO
    if afirmaciones and tipo_modelo != "sin_evidencia":
        return "respuesta", SIN_CONTRATO if sin_verificar else None
    if sin_verificar:
        return "bloqueo", VERIFICAR
    if candidatos:
        return "aclaracion", ELEGIR
    if tipo_modelo == "aclaracion":
        return "aclaracion", _pregunta_segura(aclaracion)
    return "sin_evidencia", None
