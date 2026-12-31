"""El proceso debe leer los archivos. Cambiar el documento tiene que cambiar el resultado."""

import re
from pathlib import Path

import pymupdf
import pytest

from pipeline.documentos import extraer, validar

RAIZ = Path(__file__).resolve().parents[1]
META_POLITICA = {"id": "POL-X", "tipo": "politica", "titulo": "Política inventada", "sku": None, "version": 9}
META_FICHA = {"id": "FT-X", "tipo": "ficha", "titulo": "Ficha inventada", "sku": "INS-777", "version": 1}


def _pdf_texto(ruta: Path) -> Path:
    doc = pymupdf.open()
    pagina = doc.new_page()
    pagina.insert_text((50, 60), "Política inventada", fontsize=15, fontname="hebo")
    pagina.insert_text((50, 110), "3. Plazo", fontsize=11, fontname="hebo")
    pagina.insert_text(
        (50, 130), "Se aceptan devoluciones dentro de los 27 días naturales desde la recepción.", fontsize=10
    )
    pagina.insert_text((50, 170), "4. Condiciones", fontsize=11, fontname="hebo")
    pagina.insert_text((50, 190), "El empaque debe estar cerrado y con sello azul.", fontsize=10)
    doc.save(ruta)
    return ruta


def _pdf_escaneado(ruta: Path, temperatura: str) -> Path:
    doc = pymupdf.open()
    pagina = doc.new_page()
    pagina.insert_text((50, 60), "Ficha inventada", fontsize=16, fontname="hebo")
    filas = [
        ("Condiciones de conservación", "Valor"),
        ("Temperatura de almacenamiento", temperatura),
        ("Vida útil", "19 meses"),
    ]
    for i, (izquierda, derecha) in enumerate(filas):
        y = 120 + i * 34
        pagina.draw_rect(pymupdf.Rect(50, y, 330, y + 34))
        pagina.draw_rect(pymupdf.Rect(330, y, 540, y + 34))
        pagina.insert_text((60, y + 22), izquierda, fontsize=13)
        pagina.insert_text((340, y + 22), derecha, fontsize=13)
    imagen = pagina.get_pixmap(dpi=200)
    final = pymupdf.open()
    final.new_page(width=612, height=792).insert_image(pymupdf.Rect(0, 0, 612, 792), pixmap=imagen)
    final.save(ruta)
    return ruta


def _todo(extraccion) -> str:
    return "\n".join(f.texto for f in extraccion.fragmentos)


def test_el_proceso_no_conoce_el_generador() -> None:
    for archivo in (RAIZ / "pipeline").glob("*.py"):
        codigo = archivo.read_text(encoding="utf-8")
        assert not re.search(r"datos\.generar|CONTENIDO|FT-00\d|CT-00\d|POL-(DEV|GAR)", codigo), archivo.name


def test_una_politica_nueva_se_lee_del_archivo(tmp_path: Path) -> None:
    resultado = extraer(_pdf_texto(tmp_path / "x.pdf"), META_POLITICA)
    plazo = next(f for f in resultado.fragmentos if "27 días" in f.texto)
    assert (plazo.tema, plazo.parametros["plazo"], plazo.parametros["unidad"]) == ("devolucion", 27, "dias")
    assert "Plazo" in plazo.seccion
    assert "sello azul" in _todo(resultado)


def test_el_ocr_respeta_otros_valores(tmp_path: Path) -> None:
    resultado = extraer(_pdf_escaneado(tmp_path / "x.pdf", "3 °C a 7 °C"), META_FICHA)
    assert resultado.paginas[0].metodo == "ocr"
    assert "3 °C a 7 °C" in _todo(resultado) and "19 meses" in _todo(resultado)
    assert validar(resultado, cadena_frio=True) == []


@pytest.mark.parametrize("leida", ["28 °C", "25 °C"])
def test_una_temperatura_sospechosa_no_se_corrige_ni_se_publica(tmp_path: Path, leida: str) -> None:
    resultado = extraer(_pdf_escaneado(tmp_path / "x.pdf", leida), META_FICHA)
    assert leida in _todo(resultado)
    assert "2 °C a 8 °C" not in _todo(resultado)
    assert validar(resultado, cadena_frio=True)
