from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path
from typing import Any

import pymupdf as fitz
import pytest

from datos.generar import generar
from pipeline.contratos import extraer as extraer_contrato
from pipeline.documentos import _publicar, cargar_documentos, extraer, validar


@pytest.fixture(scope="module")
def documentos(tmp_path_factory: Any) -> tuple[Path, list[dict[str, str]]]:
    carpeta = tmp_path_factory.mktemp("documentos-nova")
    return carpeta, generar(carpeta)


def test_generador_crea_documentos_manifiesto_y_huellas_estables(documentos: tuple[Path, list[dict[str, str]]]) -> None:
    carpeta, primera = documentos
    huellas_antes = {
        archivo.name: hashlib.sha256(archivo.read_bytes()).hexdigest()
        for archivo in carpeta.iterdir()
        if archivo.is_file()
    }
    segunda = generar(carpeta)
    huellas_despues = {
        archivo.name: hashlib.sha256(archivo.read_bytes()).hexdigest()
        for archivo in carpeta.iterdir()
        if archivo.is_file()
    }
    assert len(primera) == len(segunda) == 7
    assert huellas_antes == huellas_despues
    assert (carpeta / "pol-dev.docx").is_file()
    assert (carpeta / "pol-gar.docx").is_file()
    manifiesto = json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8"))["documentos"]
    assert len(manifiesto) == 7
    assert {item["titulo"].split("·")[-1].strip() for item in manifiesto if item["tipo"] == "contrato"} == {
        "Farmacia del Valle",
        "Clínica Sierra",
    }
    assert "generar(" not in inspect.getsource(cargar_documentos)


def test_pdf_tiene_todas_las_paginas_y_contenido_dentro_del_area(documentos: tuple[Path, list[dict[str, str]]]) -> None:
    carpeta = documentos[0]
    manifiesto = json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8"))["documentos"]
    for item in manifiesto:
        with fitz.open(carpeta / item["pdf"]) as documento:
            assert len(documento) == item["paginas"]
            for pagina in documento:
                pix = pagina.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                assert pix.width > 0 and pix.height > 0
                if item["id"] == "FT-002":
                    assert not pagina.get_text().strip()
                    assert pagina.get_images(full=True)
                    continue
                bloques = [fitz.Rect(bloque[:4]) for bloque in pagina.get_text("blocks") if str(bloque[4]).strip()]
                assert bloques
                assert all(pagina.rect.contains(caja) for caja in bloques)
                palabras = len(pagina.get_text().split())
                assert 120 <= palabras <= 250, (item["id"], pagina.number + 1, palabras)
                for indice, caja in enumerate(bloques):
                    for otra in bloques[indice + 1 :]:
                        interseccion = caja & otra
                        assert interseccion.is_empty or interseccion.get_area() < 1, (item["id"], interseccion)
    ruta_ft003 = carpeta / next(Path(item["pdf"]).name for item in manifiesto if item["id"] == "FT-003")
    with fitz.open(ruta_ft003) as documento:
        filas = documento[0].find_tables().tables[0].extract()
        assert any("Capacidad" in str(celda) for fila in filas for celda in fila)


def test_ft002_ocr_lee_la_tabla_sin_alterar_cifras(documentos: tuple[Path, list[dict[str, str]]]) -> None:
    carpeta, archivos = documentos
    ruta = carpeta / next(Path(item["pdf"]).name for item in archivos if item["id"] == "FT-002")
    meta = {"id": "FT-002", "titulo": "Solución tampón", "sku": "INS-002"}
    resultado = extraer(ruta, meta)
    assert [pagina.metodo for pagina in resultado.paginas] == ["ocr", "ocr"]
    tabla = resultado.paginas[1].tabla
    texto_tabla = " | ".join(" ".join(fila) for fila in tabla)
    for valor in ("2", "8", "24 meses", "30 días"):
        assert valor in texto_tabla
    assert any("Temperatura de almacenamiento" in " ".join(fila) for fila in tabla)
    assert not validar(resultado, cadena_frio=True)
    assert any(
        fragmento.pagina == 2 and "temperatura de la solución" in fragmento.texto.casefold()
        for fragmento in resultado.fragmentos
    )
    assert all(cambio["antes"] != cambio["despues"] for cambio in resultado.paginas[1].detalle["normalizaciones"])


def test_fragmentos_usan_metadatos_generales_y_no_publican_paratexto(
    documentos: tuple[Path, list[dict[str, str]]],
) -> None:
    carpeta, archivos = documentos
    pol_dev = carpeta / next(Path(item["pdf"]).name for item in archivos if item["id"] == "POL-DEV")
    politica = extraer(pol_dev, {"id": "POL-DEV", "tipo": "politica", "titulo": "Política de devoluciones"})
    exclusiones = next(fragmento for fragmento in politica.fragmentos if fragmento.seccion.startswith("5."))
    assert exclusiones.tema == "devolucion"
    assert exclusiones.texto.startswith("Política de devoluciones · POL-DEV · ")
    assert all("Documento sintético" not in fragmento.texto for fragmento in politica.fragmentos)

    ft002 = carpeta / next(Path(item["pdf"]).name for item in archivos if item["id"] == "FT-002")
    ficha = extraer(ft002, {"id": "FT-002", "tipo": "ficha", "titulo": "Ficha técnica de solución", "sku": "INS-002"})
    tabla = next(fragmento for fragmento in ficha.fragmentos if fragmento.pagina == 2)
    assert tabla.texto.startswith("Ficha técnica de solución · INS-002 · ")
    assert not {"plazo", "unidad", "desde"} & tabla.parametros.keys()
    assert all(
        "Documento sintético" not in pagina.texto and "Nova Industrial" not in pagina.texto for pagina in ficha.paginas
    )


def test_contratos_extraen_clausulas_completas_y_en_su_pagina(documentos: tuple[Path, list[dict[str, str]]]) -> None:
    carpeta, items = documentos
    archivos = {item["id"]: carpeta / Path(item["pdf"]).name for item in items}
    c001 = extraer_contrato(archivos["CT-001"], "CT-001", "C-001")
    c002 = extraer_contrato(archivos["CT-002"], "CT-002", "C-002")
    assert 6 <= len(c001) <= 9
    assert 6 <= len(c002) <= 9
    clausula = next(item for item in c001 if item["numero"] == "7.2")
    garantia = next(item for item in c002 if item["numero"] == "5.1")
    assert clausula["pagina"] == garantia["pagina"] == 2
    assert "7.2" not in clausula["texto"] and "5.1" not in garantia["texto"]
    assert "45 días naturales" in clausula["texto"]
    assert "24 meses" in garantia["texto"]
    assert "Esta cláusula no modifica las devoluciones" in garantia["texto"]


def test_publicacion_postgresql_repeticion_version_y_borrado(
    documentos: tuple[Path, list[dict[str, str]]], base_de_prueba: dict[str, Any]
) -> None:
    from api.nucleo.db import sesion_ingesta

    carpeta, items = documentos
    archivo = carpeta / next(Path(item["pdf"]).name for item in items if item["id"] == "POL-DEV")
    meta = {
        "id": "POL-TEST-VERSION",
        "tipo": "politica",
        "titulo": "Política de prueba",
        "sku": None,
        "version": 1,
        "audiencia": "agentes",
    }
    resultado = extraer(archivo, meta)
    with sesion_ingesta() as con:
        primera = _publicar(con, meta, archivo, archivo, resultado)
        repetida = _publicar(con, meta, archivo, archivo, resultado)
        assert primera["estado"] == "publicado"
        assert repetida["estado"] == "sin_cambios"
        meta_nueva = {**meta, "version": 2}
        nueva = _publicar(con, meta_nueva, archivo, archivo, resultado)
        assert nueva["estado"] == "publicado"
        from api.busqueda import buscar

        encontradas = lambda: [
            e for e in buscar(con, "devoluciones 30 días", k=30) if e.id.startswith(f"FRG:{meta['id']}")
        ]
        assert encontradas()
        versiones = con.execute(
            "SELECT version,vigente FROM documento_version WHERE id_documento=%s ORDER BY version", (meta["id"],)
        ).fetchall()
        assert versiones == [{"version": 1, "vigente": False}, {"version": 2, "vigente": True}]
        con.execute("DELETE FROM documento_version WHERE id_documento=%s", (meta["id"],))
        assert (
            con.execute("SELECT count(*) AS n FROM fragmento WHERE id_documento=%s", (meta["id"],)).fetchone()["n"] == 0
        )
        assert not encontradas()
