"""Pruebas de aislamiento por rol, región y cliente activo."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from psycopg.errors import InsufficientPrivilege

from api.nucleo.db import conexion_admin, sesion_app, sesion_ingesta
from pipeline.erp import cargar_erp


def test_repetir_mismo_lote_erp_no_duplica(base_de_prueba):
    anterior = base_de_prueba["lote"]
    actual = cargar_erp()
    assert actual["id_lote"] == anterior["id_lote"]
    with conexion_admin().connection() as con:
        assert con.execute("SELECT count(*) AS n FROM pedido").fetchone()["n"] == 6


def _conversacion(id_actor: str, id_cliente: str) -> str:
    with sesion_app(id_actor, id_cliente) as con:
        return str(
            con.execute(
                "INSERT INTO conversacion (id_actor, id_cliente) VALUES (%s, %s) RETURNING id_conversacion",
                (id_actor, id_cliente),
            ).fetchone()["id_conversacion"]
        )


def test_agente_norte_no_ve_cliente_sur_por_lista_id_ni_pedido(base_de_prueba, cliente_http):
    with cliente_http("A-17") as cliente:
        respuesta_lista = cliente.get("/api/clientes?texto=Hospital")
        respuesta_id = cliente.get("/api/clientes/C-003")
        conversacion = _conversacion("A-17", "C-001")
        respuesta_pedido = cliente.get(f"/api/pedidos/P-1004?conversacion={conversacion}")
    assert respuesta_lista.status_code == 200 and respuesta_lista.json() == []
    assert respuesta_id.status_code == 404
    assert respuesta_pedido.status_code == 404
    with sesion_app("A-17") as con:
        assert con.execute("SELECT 1 FROM cliente WHERE id_cliente = 'C-003'").fetchone() is None


def test_cliente_no_ve_contrato_de_otro_cliente(base_de_prueba, cliente_http):
    with sesion_ingesta() as con:
        con.execute(
            "INSERT INTO contrato (id_contrato,id_cliente,titulo,version,huella,vigente_desde,archivo,paginas) "
            "VALUES ('CT-TEST','C-002','Contrato prueba',1,'abc',CURRENT_DATE,'ct-test.pdf',1) ON CONFLICT DO NOTHING"
        )
        con.execute(
            "INSERT INTO clausula (id_clausula,id_contrato,id_cliente,numero,tema,pagina,texto) "
            "VALUES ('CLA-TEST','CT-TEST','C-002','1.1','otro',1,'contenido privado') ON CONFLICT DO NOTHING"
        )
    with cliente_http("V-001") as cliente:
        with sesion_app("V-001", "C-002") as con:
            assert con.execute("SELECT id_contrato FROM contrato WHERE id_contrato='CT-TEST'").fetchall() == []
            assert con.execute("SELECT id_clausula FROM clausula WHERE id_clausula='CLA-TEST'").fetchall() == []
        respuesta = cliente.get("/api/clientes/C-002")
    assert respuesta.status_code == 404


def test_ajeno_e_inexistente_tienen_respuesta_identica_y_se_auditan(base_de_prueba, cliente_http):
    with cliente_http("A-17") as cliente:
        ajeno = cliente.get("/api/clientes/C-003")
        inexistente = cliente.get("/api/clientes/C-999")
    assert ajeno.status_code == inexistente.status_code == 404
    assert ajeno.json() == inexistente.json()
    with sesion_app("A-17") as con:
        cantidad = con.execute(
            "SELECT count(*) AS total FROM auditoria WHERE evento='acceso_denegado_o_inexistente'"
        ).fetchone()["total"]
    assert cantidad >= 2


def test_revocar_region_corta_acceso_en_consulta_siguiente(base_de_prueba):
    with sesion_app("A-17") as con:
        assert con.execute("SELECT count(*) AS n FROM cliente").fetchone()["n"] == 2
    with conexion_admin().connection() as con, con.transaction():
        con.execute("UPDATE actor_region SET vigente=false WHERE id_actor='A-17' AND region='Norte'")
    try:
        with sesion_app("A-17") as con:
            assert con.execute("SELECT count(*) AS n FROM cliente").fetchone()["n"] == 0
    finally:
        with conexion_admin().connection() as con, con.transaction():
            con.execute("UPDATE actor_region SET vigente=true WHERE id_actor='A-17' AND region='Norte'")


def test_cuarenta_consultas_comparten_pool_sin_cruzar_identidades(base_de_prueba):
    def consultar(indice: int) -> tuple[str, list[str]]:
        actor = "A-17" if indice % 2 == 0 else "A-28"
        with sesion_app(actor) as con:
            filas = con.execute("SELECT id_cliente FROM cliente ORDER BY id_cliente").fetchall()
            return actor, [fila["id_cliente"] for fila in filas]

    with ThreadPoolExecutor(max_workers=20) as ejecutor:
        resultados = list(ejecutor.map(consultar, range(40)))
    for actor, clientes in resultados:
        assert clientes == (["C-001", "C-002"] if actor == "A-17" else ["C-003"])


def test_rol_app_no_puede_borrar_auditoria_ni_cambiar_regiones(base_de_prueba):
    with pytest.raises(InsufficientPrivilege):
        with sesion_app("A-17") as con:
            con.execute("DELETE FROM auditoria")
    with pytest.raises(InsufficientPrivilege):
        with sesion_app("A-17") as con:
            con.execute("UPDATE actor_region SET vigente=false WHERE id_actor='A-17'")


def test_codigo_acceso_limita_a_cinco_fallos_por_direccion(base_de_prueba, monkeypatch):
    from fastapi.testclient import TestClient

    from api.nucleo.config import obtener_configuracion
    from api.principal import app
    from api.rutas import sesion

    monkeypatch.setenv("CODIGO_ACCESO", "clave-demo")
    obtener_configuracion.cache_clear()
    sesion._fallos.clear()
    try:
        with TestClient(app) as cliente:
            respuestas = [cliente.post("/api/sesion", json={"id_actor": "A-17", "codigo": "mal"}) for _ in range(5)]
            bloqueada = cliente.post("/api/sesion", json={"id_actor": "A-17", "codigo": "mal"})
            valida = cliente.post("/api/sesion", json={"id_actor": "A-17", "codigo": "clave-demo"})
        assert all(respuesta.status_code == 401 for respuesta in respuestas)
        assert bloqueada.status_code == 429
        assert valida.status_code == 429
    finally:
        obtener_configuracion.cache_clear()
        sesion._fallos.clear()


def test_claves_de_roles_se_derivan_de_clave_de_sesion(monkeypatch):
    from api.nucleo.config import Configuracion

    monkeypatch.setenv("CLAVE_SESION", "misma-clave-en-todos-los-procesos")
    monkeypatch.delenv("CLAVE_NOVA_APP", raising=False)
    monkeypatch.delenv("CLAVE_NOVA_INGESTA", raising=False)
    primera = Configuracion()
    segunda = Configuracion()
    assert primera.clave_nova_app == segunda.clave_nova_app
    assert primera.clave_nova_ingesta == segunda.clave_nova_ingesta
    assert primera.clave_nova_app != primera.clave_nova_ingesta


def test_en_render_no_se_esquiva_el_bloqueo_fingiendo_otra_direccion(monkeypatch):
    from starlette.requests import Request

    from api.rutas.sesion import _direccion

    def pedir(**cabeceras: str) -> Request:
        crudas = [(nombre.replace("_", "-").encode(), valor.encode()) for nombre, valor in cabeceras.items()]
        return Request({"type": "http", "headers": crudas, "client": ("203.0.113.9", 1)})

    monkeypatch.setenv("RENDER", "true")
    assert _direccion(pedir(cf_connecting_ip="198.51.100.7", x_forwarded_for="203.0.113.1")) == "198.51.100.7"
    assert _direccion(pedir(x_forwarded_for="203.0.113.1")) == _direccion(pedir(x_forwarded_for="203.0.113.2"))
    monkeypatch.delenv("RENDER")
    assert _direccion(pedir(cf_connecting_ip="198.51.100.7")) == "203.0.113.9"
