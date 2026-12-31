from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any

from openai import OpenAI, OpenAIError

from api.nucleo.config import obtener_configuracion

logger = logging.getLogger(__name__)


def _falso(texto: str, dimensiones: int) -> list[float]:
    normal = " ".join(re.findall(r"\w+", texto.lower()))
    padded = f"  {normal}  "
    vector = [0.0] * dimensiones
    for indice in range(max(1, len(padded) - 2)):
        tri = padded[indice : indice + 3]
        digest = hashlib.sha256(tri.encode("utf-8")).digest()
        posicion = int.from_bytes(digest[:4], "big") % dimensiones
        vector[posicion] += 1.0 if digest[4] & 1 else -1.0
    norma = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norma for x in vector]


def _con_prefijo(textos: list[str], es_pregunta: bool) -> list[str]:
    """Gemini Embedding 2 pide distinguir la pregunta del documento con un prefijo."""
    inicio = "task: question answering | query: " if es_pregunta else "title: none | text: "
    return [inicio + texto for texto in textos]


def vectorizar(textos: list[str], *, es_pregunta: bool = False) -> list[list[float] | None]:
    configuracion = obtener_configuracion()
    proveedor = configuracion.vectores_proveedor
    dimensiones = configuracion.vectores_dimensiones
    if proveedor == "ninguno":
        return [None for _ in textos]
    if proveedor == "falso":
        return [_falso(texto, dimensiones) for texto in textos]
    if configuracion.vectores_externos and configuracion.residencia != "aprobada":
        raise ValueError("RESIDENCIA=aprobada es obligatoria para enviar textos a un destino externo.")
    if proveedor != "local" and not configuracion.vectores_externos:
        raise ValueError(f"Proveedor de vectores no soportado: {proveedor}")
    if configuracion.vectores_externos and not configuracion.vectores_clave:
        # Sin esto, la librería tomaría OPENAI_API_KEY del equipo y la enviaría a otro proveedor.
        raise OpenAIError(f"Falta la clave de {proveedor} para la búsqueda por significado.")
    clave = configuracion.vectores_clave or ("local" if proveedor == "local" else None)
    espera = 15 if es_pregunta else 60
    cliente = OpenAI(api_key=clave, base_url=configuracion.vectores_url or None, timeout=espera, max_retries=0)
    opciones: dict[str, Any] = {
        "model": configuracion.vectores_nombre,
        "input": _con_prefijo(textos, es_pregunta) if proveedor == "gemini" else textos,
    }
    if configuracion.vectores_externos:
        opciones["dimensions"] = dimensiones
    respuesta = cliente.embeddings.create(**opciones)
    vectores = [list(item.embedding) for item in respuesta.data]
    if proveedor == "local":
        for vector in vectores:
            recibidas = len(vector)
            if recibidas != dimensiones:
                raise ValueError(f"El proveedor local devolvió {recibidas} dimensiones; se configuraron {dimensiones}.")
    return vectores


def modelo_de_vectores() -> str | None:
    configuracion = obtener_configuracion()
    if configuracion.vectores_proveedor == "ninguno":
        return None
    nombre = "falso" if configuracion.vectores_proveedor == "falso" else configuracion.vectores_nombre
    return f"{configuracion.vectores_proveedor}:{nombre}:{configuracion.vectores_dimensiones}"


def vectorizar_si_disponible(textos: list[str], *, es_pregunta: bool = False) -> list[list[float]] | None:
    try:
        vectores = vectorizar(textos, es_pregunta=es_pregunta)
    except OpenAIError as error:
        logger.warning("Sin servidor de vectores (%s). La búsqueda sigue solo por palabras.", type(error).__name__)
        return None
    return None if any(vector is None for vector in vectores) else vectores
