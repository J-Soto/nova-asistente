from __future__ import annotations

import json
import os
from typing import Any
from urllib.request import urlopen

import pytest

from api import busqueda


@pytest.fixture(scope="module")
def documentos_publicados(base_de_prueba: dict[str, Any]) -> None:
    from pipeline.documentos import cargar_documentos

    cargar_documentos()


def _servidor_de_vectores() -> tuple[str, str] | None:
    """Usa el servidor local de vectores si está encendido con bge-m3 (o el nombre indicado)."""
    url = os.getenv("VECTORES_PRUEBA_URL", "http://127.0.0.1:11434/v1")
    try:
        with urlopen(f"{url}/models", timeout=1) as respuesta:
            nombres = [str(modelo["id"]).removesuffix(":latest") for modelo in json.load(respuesta)["data"]]
    except (OSError, ValueError, KeyError):
        return None
    preferidos = (os.getenv("VECTORES_PRUEBA_NOMBRE", ""), "nova-vectores", "bge-m3")
    return next(((url, nombre) for nombre in preferidos if nombre in nombres), None)


def test_por_significado_encuentra_lo_que_no_comparte_palabras(documentos_publicados: None) -> None:
    from api.nucleo.config import obtener_configuracion
    from api.nucleo.db import sesion_ingesta
    from pipeline.documentos import completar_vectores

    servidor = _servidor_de_vectores()
    if servidor is None:
        pytest.skip("Necesita un modelo de vectores real: enciende uno local con bge-m3.")
    cfg = obtener_configuracion()
    cfg.vectores_proveedor, cfg.vectores_url, cfg.vectores_nombre = "local", *servidor
    with sesion_ingesta() as con:
        assert completar_vectores(con) > 0
        por_palabras = busqueda.buscar(con, "se rompió la caja", tipo="politica", con_vector=False)
        por_significado = busqueda.buscar(con, "se rompió la caja", tipo="politica")
        con.execute("UPDATE fragmento SET embedding=NULL, embedding_modelo=NULL")
    assert por_palabras == []
    assert "Embalaje" in por_significado[0].seccion


def test_busqueda_documentos_del_repositorio(documentos_publicados: None, base_de_prueba: dict[str, Any]) -> None:
    from api.nucleo.db import sesion_ingesta

    with sesion_ingesta() as con:
        temperatura = busqueda.buscar(con, "temperatura de la soluci\u00f3n", sku="INS-002", tipo="ficha")
        assert temperatura and any(item.id.startswith("FRG:FT-002") for item in temperatura)
        fragmentos_contrato = con.execute(
            "SELECT count(*) AS n FROM fragmento WHERE id_documento=%s", ("CT-001",)
        ).fetchone()
        assert fragmentos_contrato["n"] == 0


def test_sin_vector_no_se_calcula_ninguno(base_de_prueba, monkeypatch) -> None:
    from api.nucleo.db import sesion_app

    monkeypatch.setattr(
        busqueda, "vectorizar_si_disponible", lambda *_, **__: pytest.fail("no debía calcular vectores")
    )
    with sesion_app("A-17") as con:
        assert isinstance(busqueda.buscar(con, "condiciones de garantía", con_vector=False), list)
