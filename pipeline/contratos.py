from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pymupdf as fitz

_ENCABEZADO = re.compile(r"^\s*(\d+(?:\.\d+)*\.?)\s+(.+?)\s*$")


_MARGEN = 0.2


def _lineas(pagina: fitz.Page) -> list[tuple[str, float, bool, float]]:
    """Texto, tamaño, si va en negrita y a qué altura de la página está, de 0 a 1."""
    salida = []
    for bloque in pagina.get_text("dict").get("blocks", []):
        for linea in bloque.get("lines", []):
            spans = linea.get("spans", [])
            texto = "".join(str(span.get("text", "")) for span in spans).strip()
            if texto:
                salida.append(
                    (
                        texto,
                        max((float(span.get("size", 0)) for span in spans), default=0),
                        any(int(span.get("flags", 0)) & 16 for span in spans),
                        round(linea["bbox"][1] / pagina.rect.height, 2),
                    )
                )
    return salida


def _clave(texto: str, altura: float) -> tuple[str, float]:
    return re.sub(r"\d+", "#", texto), altura


def _repetidas(paginas: list[list[tuple[str, float, bool, float]]]) -> set[tuple[str, float]]:
    """Encabezado y pie: el mismo texto, sin contar números, a la misma altura en varias páginas y cerca del borde."""
    vistas: dict[tuple[str, float], int] = {}
    for lineas in paginas:
        for clave in {_clave(texto, altura) for texto, _, _, altura in lineas if not _MARGEN < altura < 1 - _MARGEN}:
            vistas[clave] = vistas.get(clave, 0) + 1
    return {clave for clave, veces in vistas.items() if veces > 1}


def extraer(ruta: str | Path, id_contrato: str, id_cliente: str) -> list[dict[str, Any]]:
    """Una cláusula sigue abierta hasta el próximo encabezado, aunque cambie de página. Se cita donde empieza."""
    with fitz.open(ruta) as archivo:
        paginas = [_lineas(pagina) for pagina in archivo]
    repetidas = _repetidas(paginas)
    utiles = [
        [(texto, tamano, negrita) for texto, tamano, negrita, altura in todas if _clave(texto, altura) not in repetidas]
        for todas in paginas
    ]
    cuerpo = sorted(tamano for lineas in utiles for _, tamano, negrita in lineas if not negrita)
    tam_cuerpo = cuerpo[len(cuerpo) // 2] if cuerpo else 0
    clausulas: list[dict[str, Any]] = []
    for pagina_num, lineas in enumerate(utiles, 1):
        for texto, tamano, negrita in lineas:
            encabezado = _ENCABEZADO.match(texto) if negrita or tamano >= tam_cuerpo + 0.4 else None
            if encabezado:
                numero = encabezado.group(1).rstrip(".")
                clausulas.append(
                    {
                        "id_clausula": f"{id_contrato}:{numero}",
                        "id_contrato": id_contrato,
                        "id_cliente": id_cliente,
                        "numero": numero,
                        "titulo": encabezado.group(2),
                        "pagina": pagina_num,
                        "texto": "",
                    }
                )
            elif clausulas:
                clausulas[-1]["texto"] = f"{clausulas[-1]['texto']} {texto}".strip()
    return [clausula for clausula in clausulas if clausula["texto"]]


def huella(ruta: str | Path) -> str:
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()
