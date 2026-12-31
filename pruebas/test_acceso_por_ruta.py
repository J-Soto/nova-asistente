"""Cada regla de acceso se prueba en todas las rutas. Si se agrega una ruta sin clasificarla aquí, falla la primera prueba."""

import json
from datetime import datetime
from uuid import uuid4

import httpx
import pytest

from api import casos
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import reiniciar_operacion, sesion_app, sesion_ingesta

HILO, CASO = "conversacion={hilo}", "/api/borradores/{operacion}"
DE_UNA_CONVERSACION = {
    "GET /api/conversaciones/{id_conversacion}": ("GET", "/api/conversaciones/{hilo}", None),
    "POST /api/conversaciones/{id_conversacion}/turnos": (
        "POST",
        "/api/conversaciones/{hilo}/turnos",
        {"texto": "P-1001"},
    ),
    "GET /api/pedidos/{id_pedido}": ("GET", "/api/pedidos/P-1001?" + HILO, None),
    "GET /api/citas/{id}": ("GET", "/api/citas/{clausula}?" + HILO, None),
    "GET /api/citas/{id}/imagen": ("GET", "/api/citas/{clausula}/imagen?" + HILO, None),
    "GET /api/borradores/{id_operacion}": ("GET", CASO + "?" + HILO, None),
    "PATCH /api/borradores/{id_operacion}": (
        "PATCH",
        CASO + "?" + HILO,
        {"huella": "x", "cambios": {"descripcion": "Otra"}},
    ),
    "POST /api/borradores/{id_operacion}/confirmaciones": ("POST", CASO + "/confirmaciones?" + HILO, {"huella": "x"}),
    "POST /api/borradores/{id_operacion}/conciliar": ("POST", CASO + "/conciliar?" + HILO, None),
}
FILTRADAS_POR_CLIENTE = {
    "GET /api/clientes",
    "GET /api/clientes/{id_cliente}",
    "POST /api/conversaciones",
    "GET /api/crm/control",
    "GET /api/auditoria/{traza}",
}
SIN_DATOS_DE_CLIENTES = {
    "GET /api/perfiles",
    "POST /api/sesion",
    "GET /api/salud",
    "POST /api/demo/reiniciar",
    "GET /api/ingesta/documentos",
    "GET /api/ingesta/documentos/{id_documento}",
    "GET /api/ingesta/erp",
    "GET /api/ingesta/documentos/{id_documento}/paginas/{numero}/imagen",
    "POST /api/ingesta/documentos/{id_documento}/reprocesar",
}


@pytest.fixture(scope="module")
def documentos(base_de_prueba) -> None:
    from pipeline.documentos import cargar_documentos
    from pipeline.erp import cargar_erp

    cargar_documentos()
    cargar_erp()


@pytest.fixture
def farmacia(documentos, cliente_http, monkeypatch) -> dict[str, str]:
    """Laura atendió a Farmacia del Valle, con la llamada verificada, y dejó un borrador."""
    reiniciar_operacion()
    cfg = obtener_configuracion()
    cfg.modelo_proveedor, cfg.limite_turnos_minuto = "ninguno", 1000
    monkeypatch.setattr(casos, "_crm", lambda: (_ for _ in ()).throw(httpx.ConnectError("sin CRM")))
    with cliente_http("A-17") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True}).json()[
            "id_conversacion"
        ]
        turno = http.post(f"/api/conversaciones/{hilo}/turnos", json={"texto": "¿Puedo devolver el P-1001?"}).json()
    clausula = next(e["id"] for e in turno["evidencias"] if e["id"].startswith("CLA:"))
    with sesion_app("A-17", "C-001") as con:
        borrador = casos.proponer(
            con,
            {"id_conversacion": hilo, "id_actor": "A-17", "id_cliente": "C-001"},
            uuid4(),
            "crear",
            "devolucion",
            "Exceso de guantes",
            "P-1001",
            None,
        )
    return {"hilo": hilo, "clausula": clausula, "operacion": borrador["id_operacion"], "traza": turno["traza"]}


def pedir(http, puerta: tuple, datos: dict[str, str]):
    metodo, ruta, cuerpo = puerta
    return http.request(metodo, ruta.format(**datos), json=cuerpo)


def test_todas_las_rutas_estan_clasificadas() -> None:
    from api.principal import app

    rutas = {
        f"{metodo.upper()} {ruta}"
        for ruta, metodos in app.openapi()["paths"].items()
        for metodo in metodos
        if ruta.startswith("/api/")
    }
    assert rutas == set(DE_UNA_CONVERSACION) | FILTRADAS_POR_CLIENTE | SIN_DATOS_DE_CLIENTES


@pytest.mark.parametrize("actor", ["A-28", "V-001"])
def test_nadie_entra_a_la_conversacion_de_otra_persona(farmacia, cliente_http, actor: str) -> None:
    with cliente_http(actor) as http:
        for nombre, puerta in DE_UNA_CONVERSACION.items():
            assert pedir(http, puerta, farmacia).status_code == 404, nombre
        assert http.get(f"/api/auditoria/{farmacia['traza']}").json() == []


def test_al_cambiar_de_region_se_cierra_todo_en_la_siguiente_carga(farmacia, cliente_http, monkeypatch) -> None:
    from pipeline import erp

    leer = erp._leer

    def trasladada(nombre: str) -> list[dict[str, str]]:
        filas = leer(nombre)
        if nombre == "perfiles.csv":
            next(f for f in filas if f["id_actor"] == "A-17")["regiones"] = "Sur"
        return filas

    monkeypatch.setattr(erp, "_leer", trasladada)
    erp.cargar_erp()
    try:
        with cliente_http("A-17") as http:
            for nombre, puerta in DE_UNA_CONVERSACION.items():
                assert pedir(http, puerta, farmacia).status_code == 404, nombre
            assert [c["id_cliente"] for c in http.get("/api/clientes").json()] == ["C-003"]
            assert http.get("/api/clientes/C-001").status_code == 404
            assert http.post("/api/conversaciones", json={"id_cliente": "C-001"}).status_code == 404
            assert http.get(f"/api/auditoria/{farmacia['traza']}").json() == []
    finally:
        monkeypatch.setattr(erp, "_leer", leer)
        erp.cargar_erp()
    with cliente_http("A-17") as http:
        assert len(http.get(f"/api/auditoria/{farmacia['traza']}").json()) > 0


def test_sin_verificar_a_quien_llama_no_sale_el_contrato_por_ninguna_ruta(farmacia, cliente_http) -> None:
    with cliente_http("A-17") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": False}).json()[
            "id_conversacion"
        ]
        datos = {**farmacia, "hilo": hilo}
        for nombre in ("GET /api/citas/{id}", "GET /api/citas/{id}/imagen"):
            assert pedir(http, DE_UNA_CONVERSACION[nombre], datos).status_code == 404, nombre
            assert pedir(http, DE_UNA_CONVERSACION[nombre], farmacia).status_code == 200, nombre
        for texto in ("¿Puedo devolver el P-1001?", "¿Qué dice la cláusula 7.2?", "¿Cuántos días tiene para devolver?"):
            salida = http.post(f"/api/conversaciones/{hilo}/turnos", json={"texto": texto}).json()
            assert "CLA:" not in json.dumps(salida) and "45 días" not in json.dumps(salida, ensure_ascii=False), texto
    with sesion_app("A-17", "C-001") as con:
        assert (
            con.execute("SELECT 1 FROM clausula").fetchall() == con.execute("SELECT 1 FROM contrato").fetchall() == []
        )


def test_el_perfil_de_cliente_no_escribe_casos(farmacia, cliente_http) -> None:
    from api.nucleo.errores import ErrorNova

    with cliente_http("V-001") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True}).json()[
            "id_conversacion"
        ]
        assert http.get("/api/crm/control").status_code == 404
        assert http.get("/api/ingesta/documentos").status_code == 403
    with pytest.raises(ErrorNova) as error, sesion_app("V-001", "C-001") as con:
        casos.proponer(
            con,
            {"id_conversacion": hilo, "id_actor": "V-001", "id_cliente": "C-001"},
            uuid4(),
            "crear",
            "producto",
            "x",
            None,
            None,
        )
    assert error.value.tipo == "solo_agentes"


def test_si_cambia_la_cuenta_o_el_dueno_del_pedido_hay_que_pedir_otro_borrador(farmacia, cliente_http) -> None:
    def confirmar():
        with cliente_http("A-17") as http:
            borrador = pedir(http, DE_UNA_CONVERSACION["GET /api/borradores/{id_operacion}"], farmacia).json()
            return http.post(
                f"/api/borradores/{farmacia['operacion']}/confirmaciones?conversacion={farmacia['hilo']}",
                json={"huella": borrador["huella"]},
            )

    for cambio, vuelta, tipo in (
        (
            "UPDATE cliente_equivalencia SET id_cuenta_crm='ACC-999' WHERE id_cliente='C-001'",
            "UPDATE cliente_equivalencia SET id_cuenta_crm='ACC-501' WHERE id_cliente='C-001'",
            "destino_cambiado",
        ),
        (
            "UPDATE pedido SET id_cliente='C-002' WHERE id_pedido='P-1001'",
            "UPDATE pedido SET id_cliente='C-001' WHERE id_pedido='P-1001'",
            "pedido_no_encontrado",
        ),
    ):
        with sesion_ingesta() as con:
            con.execute(cambio)
        try:
            respuesta = confirmar()
            assert respuesta.status_code in (409, 422) and tipo in respuesta.text
        finally:
            with sesion_ingesta() as con:
                con.execute(vuelta)


def test_editar_no_deja_campos_vacios_ni_revive_un_borrador_vencido(farmacia, cliente_http) -> None:
    ruta = f"/api/borradores/{farmacia['operacion']}?conversacion={farmacia['hilo']}"
    with cliente_http("A-17") as http:
        huella = http.get(ruta).json()["huella"]
        for cambios in ({"descripcion": None}, {"descripcion": "  "}, {"tipo": None}, {"estatus": "cerrado"}):
            assert http.patch(ruta, json={"huella": huella, "cambios": cambios}).status_code == 422, cambios
        with sesion_app("A-17", "C-001") as con:
            con.execute("UPDATE borrador_caso SET vence_en=%s", (datetime(2000, 1, 1).astimezone(),))
        assert http.get(ruta).json()["estado"] == "vencido"
        assert http.patch(ruta, json={"huella": huella, "cambios": {"descripcion": "Tarde"}}).status_code == 409


def test_las_sugerencias_guardadas_respetan_la_region_de_hoy(documentos, cliente_http) -> None:
    from api.nucleo.db import conexion_admin

    obtener_configuracion().modelo_proveedor = "ninguno"
    with cliente_http("A-17") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": None}).json()["id_conversacion"]
        assert http.post(
            f"/api/conversaciones/{hilo}/turnos", json={"texto": "¿Qué le toca a Farmacia del Valle?"}
        ).json()["candidatos"]
        with conexion_admin().connection() as con:
            con.execute("UPDATE actor_region SET vigente=false WHERE id_actor='A-17'")
        try:
            guardado = http.get(f"/api/conversaciones/{hilo}").json()["turnos"][0]["respuesta"]
            assert "C-001" not in json.dumps(guardado)
        finally:
            with conexion_admin().connection() as con:
                con.execute("UPDATE actor_region SET vigente=true WHERE id_actor='A-17'")


def test_el_numero_de_caso_no_puede_apuntar_a_otra_ruta_del_crm(farmacia) -> None:
    from api.nucleo.errores import ErrorNova

    for id_caso in ("../../control", "../seed-CAS-2001", "CAS-2001/..", "CAS-"):
        with pytest.raises(ErrorNova) as error, sesion_app("A-17", "C-001") as con:
            casos.proponer(
                con,
                {"id_conversacion": farmacia["hilo"], "id_actor": "A-17", "id_cliente": "C-001"},
                uuid4(),
                "actualizar",
                "producto",
                "x",
                None,
                id_caso,
            )
        assert error.value.tipo == "caso_invalido"
