"""La demo debe arrancar aunque la IA configurada no exista, y ponerse al día cuando aparezca."""

from pathlib import Path

import pytest

from api.busqueda import buscar
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import sesion_app, sesion_ingesta
from pipeline.documentos import cargar_documentos, completar_vectores

APAGADO = "http://127.0.0.1:9/v1"


def _modelos_guardados() -> set[str | None]:
    with sesion_ingesta() as con:
        return {fila["embedding_modelo"] for fila in con.execute("SELECT DISTINCT embedding_modelo FROM fragmento")}


@pytest.fixture(scope="module")
def cargada_sin_servidor(base_de_prueba) -> list[dict]:
    cfg = obtener_configuracion()
    antes = cfg.vectores_proveedor, cfg.vectores_url
    cfg.vectores_proveedor, cfg.vectores_url = "local", APAGADO
    with sesion_ingesta() as con:
        con.execute("UPDATE fragmento SET embedding=NULL, embedding_modelo=NULL")
    try:
        return cargar_documentos()
    finally:
        cfg.vectores_proveedor, cfg.vectores_url = antes


def test_carga_y_busca_por_palabras_sin_servidor_de_vectores(cargada_sin_servidor) -> None:
    assert len(cargada_sin_servidor) == 7
    assert _modelos_guardados() == {None}
    cfg = obtener_configuracion()
    cfg.vectores_proveedor, cfg.vectores_url = "local", APAGADO
    with sesion_app("A-17") as con:
        hallados = buscar(con, "temperatura de conservación", sku="INS-002")
    assert hallados and hallados[0].posiciones["vector"] is None


def test_clave_ausente_tampoco_detiene_la_carga(cargada_sin_servidor, monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = obtener_configuracion()
    cfg.vectores_proveedor, cfg.vectores_url, cfg.vectores_clave = "openai", APAGADO, ""
    with sesion_ingesta() as con:
        assert completar_vectores(con) == 0


def test_al_cambiar_de_modelo_se_recalculan_todos_los_vectores(cargada_sin_servidor) -> None:
    obtener_configuracion().vectores_proveedor = "falso"
    with sesion_ingesta() as con:
        con.execute("UPDATE fragmento SET embedding_modelo='local:otro:1024'")
        assert completar_vectores(con) > 0
        assert completar_vectores(con) == 0
    assert _modelos_guardados() == {"falso:falso:1024"}


def test_no_compara_con_vectores_de_otro_modelo(cargada_sin_servidor) -> None:
    obtener_configuracion().vectores_proveedor = "falso"
    with sesion_ingesta() as con:
        completar_vectores(con)
        con.execute("UPDATE fragmento SET embedding_modelo='local:otro:1024'")
    with sesion_app("A-17") as con:
        hallados = buscar(con, "guantes de nitrilo")
    assert hallados and all(e.posiciones["vector"] is None for e in hallados)


def test_las_imagenes_se_guardan_con_los_datos_y_no_con_el_codigo(cargada_sin_servidor) -> None:
    assert list((obtener_configuracion().datos_dir / "imagenes").glob("FT-002-*.png"))
    assert not (Path(__file__).resolve().parents[1] / "datos" / "documentos" / "imagenes").exists()
