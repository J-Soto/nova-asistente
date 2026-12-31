from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from api.busqueda import Evidencia

logger = logging.getLogger(__name__)

_CODIGO = re.compile(r"(?<!\w)(?:INS|CAS|CT|P)-[A-Z0-9]+(?:-[A-Z0-9]+)*(?!\w)", re.I)
_NUMERO = re.compile(
    r"(?:(?<![\w-])(-?)|(?<=\d-))(\d+(?:[.,]\d+)*)(?:\s*(d[ií]as?|semanas?|horas?|mes(?:es)?|a[nñ]os?|°\s*c|ml|%|mxn|usd|pesos|d[oó]lares))?(?!\w)",
    re.I,
)

_UNIDADES = "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve".split()
_DECENAS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90}
_EN_LETRAS = {palabra: valor for valor, palabra in enumerate(_UNIDADES)} | _DECENAS | {"un": 1, "una": 1, "cien": 100}
_EN_LETRAS |= {f"{d} y {_UNIDADES[u]}": v + u for d, v in _DECENAS.items() for u in range(1, 10)}
_CIFRA_EN_LETRAS = re.compile(
    r"\b("
    + "|".join(sorted(_EN_LETRAS, key=len, reverse=True))
    + r")(?=\s+(?:dias?|semanas?|horas?|mes(?:es)?|a[nñ]os?|grados?)\b)",
    re.I,
)
# Cantidades que no se convierten a número: solo valen si la fuente usa la misma palabra.
_CANTIDAD_EN_LETRAS = re.compile(
    r"\b(?:\w*cient[oa]s?|quinient[oa]s|mil|docenas?|quincenas?|medi[oa](?=\s+(?:dia|hora|mes|a[nñ]o)))\b", re.I
)


def _sin_tildes(texto: str) -> str:
    """Quita la tilde y conserva la ñ."""
    return unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFD", texto) if c != "\u0301"))


def con_cifras(texto: str) -> str:
    """«cuarenta y cinco días» pasa a «45 dias»: así también se comprueba lo que se escribe en letras."""
    return _CIFRA_EN_LETRAS.sub(lambda m: str(_EN_LETRAS[m.group(1).casefold()]), _sin_tildes(texto))


def _numero_normalizado(valor: str) -> str:
    """«18,400.00», «18.400,00», «18,400» y «18400» son el mismo número."""
    if "," in valor and "." in valor:
        miles, decimal = sorted(",.", key=valor.rfind)
        valor = valor.replace(miles, "").replace(decimal, ".")
    else:
        valor = valor.replace(",", ".")
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", valor):
            return valor.replace(".", "")
    return valor.rstrip("0").rstrip(".") if "." in valor else valor


def _unidad_normalizada(valor: str | None) -> str:
    if not valor:
        return ""
    unidad = re.sub(r"\s+", "", valor.casefold())
    if unidad.startswith(("dia", "día")):
        return "dias"
    if unidad.startswith("mes"):
        return "meses"
    if unidad.startswith(("semana", "hora")):
        return unidad.rstrip("s")
    if unidad in ("mxn", "usd", "pesos") or unidad.startswith("d") and unidad.endswith("lares"):
        return "moneda"
    if unidad.startswith("año"):
        return "anos"
    return "°c" if unidad.startswith("°") else unidad


def _afirmaciones_cuantificadas(texto: str) -> set[tuple[str, str]]:
    sin_codigos = _CODIGO.sub(" ", texto)
    return {
        (signo + _numero_normalizado(numero), _unidad_normalizada(unidad))
        for signo, numero, unidad in _NUMERO.findall(
            con_cifras(sin_codigos).replace("° C", "°C").replace("\u2212", "-")
        )
    }


def _codigo_no_citado(texto: str, contenido: str) -> bool:
    fuentes = {codigo.casefold() for codigo in _CODIGO.findall(contenido)}
    return any(codigo.casefold() not in fuentes for codigo in _CODIGO.findall(texto))


_NEGACION = re.compile(r"\b(?:no|nunca|ni|sin|tampoco|exclu\w+|prohib\w+|fuera)\b", re.I)
# «sin» niega solo la palabra que sigue: «se puede congelar sin restricciones» da permiso.
_NIEGA_LA_FRASE = re.compile(r"\b(?:no|nunca|ni|tampoco|exclu\w+|prohib\w+|evit\w+|fuera)\b", re.I)
_APRUEBA = re.compile(r"\b(?:aprob\w+|autoriz\w+|procede\w*)\b", re.I)
_VACIAS = frozenset(
    "para como desde hasta entre sobre segun este esta estos estas pero cuando donde cual tiene tienen debe deben puede pueden".split()
)


def _palabras(texto: str) -> set[str]:
    return {p[:6] for p in re.findall(r"[a-zñ]{4,}", _sin_tildes(texto).casefold()) if p not in _VACIAS}


_NEGADAS = re.compile(r"\b(?:no|nunca|sin)\s+((?:\w+\s+){0,2}\w+)", re.I)


def _negadas(texto: str) -> set[str]:
    return {palabra for tramo in _NEGADAS.findall(_sin_tildes(texto)) for palabra in _palabras(tramo)}


_OPUESTOS = (("maxim", "minim"), ("abiert", "cerrad"))
_PASADO = re.compile(r"\b(?:despues|pasad[oa]s|a partir|mas alla)\s+(?:de\s+)?(?:l[oa]s\s+)?\d+\s+(?:dias|meses)")


def _al_reves(texto: str, frases: list[str]) -> bool:
    """La cifra coincide pero la condición es la opuesta: «mínima» por «máxima» o «después de 30 días» por «dentro de 30 días»."""
    propio, ajenas = con_cifras(texto).casefold(), [con_cifras(f).casefold() for f in frases]
    if _PASADO.search(propio) and not any(_PASADO.search(f) for f in ajenas):
        return True
    for uno, otro in (*_OPUESTOS, *((b, a) for a, b in _OPUESTOS)):
        if uno in propio and otro not in propio:
            comunes = [len(_palabras(propio) & _palabras(f)) for f in ajenas]
            cercanas = [f for f, n in zip(ajenas, comunes) if n and n == max(comunes)]
            if any(otro in f for f in cercanas) and not any(uno in f for f in cercanas):
                return True
    return False


def contradice(texto: str, fuentes: list[Evidencia]) -> bool:
    """Compara el sentido con la fuente: «se puede congelar» frente a «no congelar», o «no se aceptan» frente a «se aceptan»."""
    propias, negadas = _palabras(texto), _negadas(texto)
    frases = [f for fuente in fuentes for f in re.split(r"(?<=[.;:|])\s+|\n", fuente.texto) if f.strip()]
    if not _NIEGA_LA_FRASE.search(texto) and _al_reves(texto, frases):
        return True
    prohibido = {p for f in frases for p in _negadas(f)}
    # Un encabezado de tabla («Congelación») no autoriza nada: solo cuentan las frases.
    permitido = {p for f in frases if len(_palabras(f)) >= 3 for p in _palabras(f) - _negadas(f)}
    if negadas & prohibido:
        return False
    if ((propias - negadas) & prohibido) - permitido and not _NIEGA_LA_FRASE.search(texto):
        return True
    if not negadas:
        return False
    parecido = max((len(propias & _palabras(f)) / len(propias) for f in frases if not _NEGACION.search(f)), default=0)
    return len(propias) >= 3 and parecido >= 0.7


_DUENOS = {"contrato": re.compile(r"\b(?:contrat|clausula)", re.I), "politica": re.compile(r"\bpolitica", re.I)}


def _plazo_de_otra_fuente(texto: str, evidencias: list[Evidencia]) -> bool:
    """«El contrato da 30 días» no vale si los 30 son de la política, aunque se citen las dos."""
    cifras = {
        tipo: _afirmaciones_cuantificadas(" ".join(e.texto for e in evidencias if e.tipo == tipo)) for tipo in _DUENOS
    }
    for tramo in re.split(r"[.;,]|\b(?:y|pero|mientras)\b", _sin_tildes(texto)):
        nombrados = [tipo for tipo, patron in _DUENOS.items() if patron.search(tramo)]
        if len(nombrados) == 1:
            propio = cifras[nombrados[0]]
            ajeno = set().union(*(c for tipo, c in cifras.items() if tipo != nombrados[0]))
            if propio and (_afirmaciones_cuantificadas(tramo) & ajeno) - propio:
                return True
    return False


_SECCION = re.compile(r"\b(?:secci[oó]n|cl[aá]usula|apartado)\s+(\d+(?:\.\d+)*)", re.I)
_ID = re.compile(r"\s*[(\[]?\s*(?:FRG|CLA|CAL|PED):[\w.:-]*\w\s*[)\]]?")


def _limpiar(texto: str) -> str:
    """Retira identificadores internos y caracteres de otros alfabetos."""
    texto = re.sub(r"[\u3040-\u30ff\u4e00-\u9fff]+", "", texto)
    texto = re.sub(r"\s+", " ", _ID.sub(" ", texto))
    texto = re.sub(r"\s+([.,;:)])", r"\1", texto).strip()
    return re.sub(r"[.,;:\s]+$", ".", texto)


def _completar(
    texto: str, citas: list[str], evidencias: dict[str, Evidencia], regla: dict[str, Any] | None
) -> list[str]:
    """Si una cifra sale de la otra fuente de la regla calculada, también se cita. Nunca busca fuera de la regla."""
    if not regla or not citas:
        return citas
    propias = [f"CAL:{regla.get('tema')}", regla.get("fuente"), regla.get("desplazada")]
    if not set(citas) & {clave for clave in propias if clave}:
        return citas
    cifras = _afirmaciones_cuantificadas(texto)
    salida = list(citas)
    if propias[0] in evidencias and propias[1] in salida and propias[0] not in salida:
        salida.append(propias[0])
    for clave in propias:
        presentes = _afirmaciones_cuantificadas(" ".join(evidencias[c].texto for c in salida if c in evidencias))
        faltan = cifras - presentes
        if (
            clave in evidencias
            and clave not in salida
            and faltan & _afirmaciones_cuantificadas(evidencias[clave].texto)
        ):
            salida.append(clave)
    for codigo in _CODIGO.findall(texto):
        pedido = f"PED:{codigo.upper()}"
        if pedido in evidencias and pedido not in salida:
            salida.append(pedido)
    return salida


def _afirmacion_valida(texto: str, citas: list[str], evidencias: dict[str, Evidencia]) -> bool:
    fuentes = [evidencias[cita] for cita in citas if cita in evidencias]
    if not texto or not fuentes or len(fuentes) != len(citas):
        return False
    contenido = " ".join(f"{f.id.replace(':', ' ')} {f.titulo} {f.texto}" for f in fuentes)
    if (
        _codigo_no_citado(texto, contenido)
        or contradice(texto, fuentes)
        or _plazo_de_otra_fuente(texto, list(evidencias.values()))
    ):
        return False
    if _APRUEBA.search(texto) and not _NIEGA_LA_FRASE.search(
        texto
    ):  # el asistente informa plazos; aprobar es de una persona
        return False
    sin_tildes = _sin_tildes(contenido).casefold()
    if any(cantidad.casefold() not in sin_tildes for cantidad in _CANTIDAD_EN_LETRAS.findall(_sin_tildes(texto))):
        return False
    if any(numero not in contenido for numero in _SECCION.findall(texto)):
        return False
    cifras = _afirmaciones_cuantificadas(_SECCION.sub(" ", texto))
    disponibles = _afirmaciones_cuantificadas(" ".join(f.texto for f in fuentes))
    valores = {valor for valor, _ in disponibles}
    return all((valor, unidad) in disponibles or (not unidad and valor in valores) for valor, unidad in cifras)


def conclusion_calculada(regla: dict[str, Any] | None, evidencias: list[Evidencia]) -> list[dict[str, Any]]:
    """Respaldo cuando la redacción del modelo no pasa el control: la conclusión tal como la calculó el código."""
    por_id = {e.id: e for e in evidencias}
    calculada = por_id.get(f"CAL:{regla.get('tema')}") if regla else None
    if not calculada or not regla.get("fuente"):
        return []
    citas = [
        calculada.id,
        *dict.fromkeys(c for c in (regla["fuente"], regla.get("desplazada"), regla.get("exclusion")) if c in por_id),
    ]
    salida = [{"texto": calculada.texto, "citas": citas}]
    aviso = por_id.get(regla.get("aviso_dano"))
    if aviso:
        plazo = aviso.parametros.get("plazo") if aviso.parametros.get("unidad") == "dias" else None
        salida.append(
            {
                "texto": f"Aparte, el daño en el embalaje se reporta en {plazo} días naturales."
                if plazo
                else aviso.texto,
                "citas": [aviso.id],
            }
        )
    return salida


def verificar(
    afirmaciones: list[dict[str, Any]],
    evidencias: list[Evidencia],
    regla: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    por_id = {e.id: e for e in evidencias}
    aceptadas: list[dict[str, Any]] = []
    descartadas = 0
    for afirmacion in afirmaciones:
        texto = _limpiar(str(afirmacion.get("texto", "")))
        citas = afirmacion.get("citas", [])
        if isinstance(citas, list):
            citas = _completar(texto, citas, por_id, regla)
        if not isinstance(citas, list) or not _afirmacion_valida(texto, citas, por_id):
            descartadas += 1
            logger.info("Afirmación descartada: %s | citas: %s", texto, citas)
            continue
        aceptadas.append({"texto": texto, "citas": citas})
    return aceptadas, descartadas
