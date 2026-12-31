from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from rapidocr import RapidOCR


@dataclass(frozen=True)
class LineaOCR:
    texto: str
    confianza: float
    x: float
    y: float
    ancho: float
    alto: float


@dataclass(frozen=True)
class ResultadoOCR:
    texto: str
    lineas: list[LineaOCR]
    confianza: float
    tabla: list[list[str]]
    detalle: dict[str, Any]


_motor: RapidOCR | None = None


def _motor_local() -> RapidOCR:
    global _motor
    if _motor is None:
        _motor = RapidOCR()
    return _motor


def _angulo(imagen: Image.Image) -> float:
    gris = np.asarray(ImageOps.grayscale(imagen).resize((450, 583)))
    mascara = gris < 165
    mejor_angulo, mejor = 0.0, -1.0
    for angulo in np.arange(-3.0, 3.01, 0.3):
        rotada = Image.fromarray((mascara * 255).astype("uint8")).rotate(float(angulo), expand=False, fillcolor=0)
        proj = np.asarray(rotada).sum(axis=1).astype(float)
        score = float(np.var(proj))
        if score > mejor:
            mejor_angulo, mejor = float(angulo), score
    return mejor_angulo


def _celdas(lineas: list[LineaOCR]) -> list[list[str]]:
    if not lineas:
        return []
    filas: list[list[LineaOCR]] = []
    for linea in sorted(lineas, key=lambda x: (x.y, x.x)):
        destino = next(
            (
                fila
                for fila in filas
                if abs((fila[0].y + fila[0].alto / 2) - (linea.y + linea.alto / 2))
                <= max(12, min(fila[0].alto, linea.alto) * 0.75)
            ),
            None,
        )
        if destino is None:
            filas.append([linea])
        else:
            destino.append(linea)
    resultado = []
    for fila in filas:
        fila.sort(key=lambda x: x.x)
        if len(fila) > 1:
            resultado.append([x.texto for x in fila])
    return resultado


def _normalizar_simbolos(lineas: list[LineaOCR]) -> tuple[list[LineaOCR], list[dict[str, str]]]:
    cambios: list[dict[str, str]] = []
    normalizadas = []
    patron = re.compile(r"(?<=\d)\s*(?:℃|º\s*[cC]?|°\s*[cC]?|[oO]\s*[cC])")
    for linea in lineas:

        def sustituir(match: re.Match[str]) -> str:
            antes = match.group(0)
            despues = " °C" if antes.startswith(" ") else "°C"
            if antes != despues:
                cambios.append({"antes": antes, "despues": despues})
            return despues

        texto = patron.sub(sustituir, linea.texto)

        def espaciar(match: re.Match[str]) -> str:
            antes = match.group(0)
            despues = f"{match.group(1)} °C a {match.group(2)} °C"
            if antes != despues:
                cambios.append({"antes": antes, "despues": despues})
            return despues

        texto = re.sub(r"(?<!\d)(\d{1,3})\s*°\s*C\s*a\s*(\d{1,3})\s*°\s*C", espaciar, texto, flags=re.I)

        def espaciar_unidad(match: re.Match[str]) -> str:
            antes = match.group(0)
            despues = f"{match.group(1)} °C"
            if antes != despues:
                cambios.append({"antes": antes, "despues": despues})
            return despues

        texto = re.sub(r"(?<!\d)(\d{1,3})\s*°\s*C(?!\w)", espaciar_unidad, texto, flags=re.I)
        normalizadas.append(LineaOCR(texto, linea.confianza, linea.x, linea.y, linea.ancho, linea.alto))
    return normalizadas, cambios


def leer(imagen: str | Path | Image.Image) -> ResultadoOCR:
    fuente = Image.open(imagen).convert("RGB") if not isinstance(imagen, Image.Image) else imagen.convert("RGB")
    angulo = _angulo(fuente)
    corregida = fuente.rotate(angulo, resample=Image.Resampling.BICUBIC, expand=False, fillcolor="white")
    salida = _motor_local()(corregida)
    cajas = getattr(salida, "boxes", None)
    textos = getattr(salida, "txts", None)
    puntajes = getattr(salida, "scores", None)
    cajas = [] if cajas is None else cajas
    textos = [] if textos is None else textos
    puntajes = [] if puntajes is None else puntajes
    lineas: list[LineaOCR] = []
    for caja, texto, score in zip(cajas, textos, puntajes):
        puntos = np.asarray(caja, dtype=float)
        lineas.append(
            LineaOCR(
                str(texto).strip(),
                float(score),
                float(puntos[:, 0].min()),
                float(puntos[:, 1].min()),
                float(np.ptp(puntos[:, 0])),
                float(np.ptp(puntos[:, 1])),
            )
        )
    lineas, cambios = _normalizar_simbolos(lineas)
    ordenadas = sorted(lineas, key=lambda x: (x.y, x.x))
    confianza = sum(x.confianza for x in lineas) / len(lineas) if lineas else 0.0
    filas_tabla = _celdas([linea for linea in lineas if linea.y < fuente.height * 0.92])
    return ResultadoOCR(
        "\n".join(x.texto for x in ordenadas),
        lineas,
        confianza,
        filas_tabla,
        {"angulo_detectado": angulo, "normalizaciones": cambios},
    )
