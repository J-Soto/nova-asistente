"""La pregunta central de la demo con los documentos reales del repositorio, sin preparar datos a medida."""

import pytest


@pytest.fixture(scope="module")
def documentos(base_de_prueba):
    from pipeline.documentos import cargar_documentos

    return cargar_documentos()


@pytest.fixture
def preguntar(documentos, cliente_http, monkeypatch):
    from api.nucleo.config import obtener_configuracion

    def _preguntar(texto: str, cliente: str = "C-001", proveedor: str = "falso", residencia: str = "aprobada") -> dict:
        monkeypatch.setattr(obtener_configuracion(), "modelo_proveedor", proveedor)
        monkeypatch.setattr(obtener_configuracion(), "residencia", residencia)
        with cliente_http("A-17") as http:
            conversacion = http.post(
                "/api/conversaciones", json={"id_cliente": cliente, "interlocutor_verificado": True}
            ).json()["id_conversacion"]
            return http.post(f"/api/conversaciones/{conversacion}/turnos", json={"texto": texto}).json()

    return _preguntar


@pytest.mark.parametrize("residencia", ["aprobada", "no_aprobada"])
def test_dia_40_manda_el_contrato(preguntar, residencia: str) -> None:
    salida = preguntar("¿Todavía puede devolver los guantes del pedido P-1001?", residencia=residencia)
    regla = salida["regla"]
    assert (regla["manda"], regla["plazo"], regla["dias_transcurridos"], regla["dentro_del_plazo"]) == (
        "contrato",
        45,
        40,
        True,
    )
    assert regla["fuente"] == "CLA:CT-001:7.2" and regla["desplazada"].startswith("FRG:POL-DEV")
    dicho = " ".join(a["texto"] for a in salida["afirmaciones"])
    assert "Dentro del plazo" in dicho and "Fuera del plazo" not in dicho


@pytest.mark.parametrize(("cliente", "manda", "plazo"), [("C-001", "politica", 12), ("C-002", "contrato", 24)])
def test_garantia_depende_del_cliente(preguntar, cliente: str, manda: str, plazo: int) -> None:
    regla = preguntar("¿Qué garantía tiene?", cliente)["regla"]
    assert (regla["manda"], regla["plazo"], regla["unidad"]) == (manda, plazo, "meses")


@pytest.mark.parametrize(
    "texto", ["¿Puedo devolver un producto refrigerado a los 40 días?", "¿Puedo devolver INS-002?"]
)
@pytest.mark.parametrize("actor", ["A-17", "V-001"])
@pytest.mark.parametrize("proveedor", ["falso", "ninguno"])
def test_refrigerados_nunca_aparecen_dentro_del_plazo(
    documentos, cliente_http, monkeypatch, actor: str, texto: str, proveedor: str
) -> None:
    """El cliente no puede leer la política interna: la exclusión tiene que salir también de su contrato."""
    from api.nucleo.config import obtener_configuracion

    monkeypatch.setattr(obtener_configuracion(), "modelo_proveedor", proveedor)
    with cliente_http(actor) as http:
        conversacion = http.post(
            "/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True}
        ).json()["id_conversacion"]
        salida = http.post(f"/api/conversaciones/{conversacion}/turnos", json={"texto": texto}).json()
    assert salida["regla"]["por_frio"] and salida["regla"]["dentro_del_plazo"] is None
    assert "excluidos de devolución" in " ".join(a["texto"] for a in salida["afirmaciones"])


def test_el_cliente_lee_fichas_pero_no_politicas_internas(documentos) -> None:
    from api.nucleo.db import sesion_app

    with sesion_app("V-001", "C-001", True) as con:
        tipos = {
            fila["tipo"]
            for fila in con.execute("SELECT DISTINCT tipo FROM documento WHERE id_documento NOT LIKE 'POL-PRUEBA%%'")
        }
    assert tipos == {"ficha"}


def test_el_pedido_refrigerado_del_cliente_queda_excluido(documentos) -> None:
    from api.asistente.precedencia import calcular
    from api.nucleo.db import sesion_app

    with sesion_app("V-001", "C-001", True) as con:
        regla, evidencias = calcular(con, "devolucion", "P-1006")
    assert (regla["manda"], regla["fuente"], regla["plazo"]) == ("exclusion_cadena_frio", "CLA:CT-001:7.2", None)
    assert len({e.id for e in evidencias}) == len(evidencias)


@pytest.mark.parametrize(
    ("texto", "motivo"),
    [
        ("P-1001", "falta_cliente"),
        ("Hi, where is order P-1001?", "falta_cliente"),
        ("hola!", "saludo"),
        ("Devolución", "consulta_vaga"),
    ],
)
def test_sin_cliente_dice_que_hacer_sin_gastar_ia(
    documentos, cliente_http, monkeypatch, texto: str, motivo: str
) -> None:
    from api.asistente import turno

    monkeypatch.setattr(turno, "_modelo", lambda *a, **k: pytest.fail("se usó la IA"))
    with cliente_http("A-17") as http:
        conversacion = http.post("/api/conversaciones", json={"id_cliente": None}).json()["id_conversacion"]
        salida = http.post(f"/api/conversaciones/{conversacion}/turnos", json={"texto": texto}).json()
    assert (salida["tipo"], salida["motivo_modo"]) == ("aclaracion", motivo) and salida["aclaracion"]


def test_sin_cliente_las_condiciones_son_solo_la_politica(documentos) -> None:
    from api.asistente.herramientas import _condiciones
    from api.nucleo.db import sesion_app

    with sesion_app("A-17") as con:
        resultado = _condiciones(
            con, {"tema": "devolucion"}, {"id_cliente": None, "interlocutor_verificado": False, "clientes_visibles": []}
        )
    assert (
        resultado.regla is None
        and [e.tipo for e in resultado.evidencias] == ["politica"]
        and "30 días" in resultado.evidencias[0].texto
    )


@pytest.mark.parametrize("proveedor", ["falso", "ninguno"])
def test_no_da_el_plazo_de_un_producto_que_no_es_del_pedido(preguntar, proveedor: str) -> None:
    salida = preguntar("Quiero devolver el INS-002 del pedido P-1001. ¿Estoy en plazo?", proveedor=proveedor)
    assert (salida["tipo"], salida["regla"], salida["afirmaciones"]) == ("aclaracion", None, [])
    assert "INS-001" in salida["aclaracion"] and "INS-002" in salida["aclaracion"]


@pytest.mark.parametrize("proveedor", ["falso", "ninguno"])
def test_el_aviso_por_dano_de_un_pedido_usa_su_propio_plazo(preguntar, proveedor: str) -> None:
    salida = preguntar(
        "¿Hasta cuándo puedo avisar que llegó rota la caja del P-1001? ¿Aún estoy a tiempo?", proveedor=proveedor
    )
    regla = salida["regla"]
    assert (regla["tema"], regla["plazo"], regla["dias_transcurridos"], regla["dentro_del_plazo"]) == (
        "aviso_dano",
        5,
        40,
        False,
    )


def test_reconoce_el_producto_refrigerado_por_su_nombre(preguntar) -> None:
    assert preguntar("¿Cuánto tiempo tengo para devolver la solución tampón de 500 ml?")["regla"]["por_frio"]
    assert not preguntar("¿Hay solución para devolver una caja de guantes?")["regla"].get("por_frio")
    assert not preguntar("Quiero devolver productos no refrigerados. ¿Qué plazo tengo?")["regla"].get("por_frio")


@pytest.mark.parametrize(
    ("texto", "cliente", "plazo"),
    [
        ("¿Cuántos meses de garantía tiene el P-1003 y desde cuándo cuentan?", "C-002", 24),
        ("¿Cuánto dura la garantía?", "C-002", 24),
    ],
)
def test_si_la_ia_contesta_con_la_politica_el_codigo_calcula(
    preguntar, monkeypatch, texto: str, cliente: str, plazo: int
) -> None:
    from api.modelo import falso

    def solo_documentos(mensajes, herramientas, ejecutar):
        r = ejecutar("buscar_documentos", {"consulta": "garantía defectos de fabricación meses", "sku": None})
        general = next(e for e in r["evidencias"] if e["parametros"].get("plazo") == 12)
        return (
            {
                "tipo": "respuesta",
                "aclaracion": None,
                "afirmaciones": [{"texto": general["texto"], "citas": [general["id"]]}],
            },
            0,
            0,
            [],
        )

    monkeypatch.setattr(falso, "conversar", solo_documentos)
    salida = preguntar(texto, cliente)
    dicho = " ".join(a["texto"] for a in salida["afirmaciones"])
    assert (
        salida["regla"]["plazo"] == plazo
        and salida["tipo"] == "respuesta"
        and "24 meses" in dicho
        and "12 meses" not in dicho
    )


def test_el_candidato_dice_si_tiene_contrato(preguntar) -> None:
    assert [c["tipo_contrato"] for c in preguntar("Clínica Sierra")["candidatos"]] == ["especial"]


def test_reconoce_el_pedido_sin_guion(preguntar) -> None:
    salida = preguntar("p1002", proveedor="ninguno")
    assert [e["id"] for e in salida["evidencias"]] == ["PED:P-1002"]


def test_datos_ilegibles_se_rechazan_sin_error_del_servidor(documentos, cliente_http) -> None:
    with cliente_http("A-17") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001"}).json()["id_conversacion"]
        assert http.post("/api/conversaciones", json={"id_cliente": ""}).status_code == 422
        for ruta in (
            "/api/clientes?texto=%00",
            "/api/clientes/a%00b",
            f"/api/pedidos/%00?conversacion={hilo}",
            f"/api/citas/FRG:%00?conversacion={hilo}",
        ):
            assert http.get(ruta).status_code == 422, ruta
        assert http.get("/api/clientes?texto=%25").json() == []
        for texto in ("P-1002\\u0000", "P-1002\\ud83d"):
            r = http.post(
                f"/api/conversaciones/{hilo}/turnos",
                content=f'{{"texto":"{texto}"}}'.encode(),
                headers={"Content-Type": "application/json"},
            )
            assert r.status_code == 200 and "PED:P-1002" in {e["id"] for e in r.json()["evidencias"]}
        malo = http.post(
            f"/api/conversaciones/{hilo}/turnos",
            content=b'{"texto":["\\ud800"]}',
            headers={"Content-Type": "application/json"},
        )
        assert malo.status_code == 422 and malo.json()["error"]["tipo"] == "dato_invalido"


def test_buscar_documentos_nunca_trae_contratos(preguntar) -> None:
    salida = preguntar("¿Qué dice la cláusula 7.2 del contrato sobre devoluciones?")
    buscadas = [
        e["id"]
        for p in salida["pasos"]
        if p["herramienta"] == "buscar_documentos"
        for e in p["resultado"]["evidencias"]
    ]
    assert buscadas and all(i.startswith("FRG:") for i in buscadas)


def test_clausulas_sin_pie_de_pagina(documentos, base_de_prueba) -> None:
    from api.nucleo.db import sesion_ingesta

    with sesion_ingesta() as con:
        filas = con.execute("SELECT id_clausula, texto FROM clausula").fetchall()
    assert len(filas) >= 12
    assert not [f for f in filas if "Página" in f["texto"] or "Documento sintético" in f["texto"]]


def test_sin_ia_no_responde_lo_que_no_sabe(preguntar) -> None:
    salida = preguntar("¿El lote secreto ZZZ-991 está aprobado?", proveedor="ninguno")
    assert salida["tipo"] == "sin_evidencia" and salida["afirmaciones"] == []


@pytest.mark.parametrize("cliente", ["C-001", "C-002"])
def test_el_plazo_general_avisa_la_exclusion_por_cadena_de_frio(preguntar, cliente: str) -> None:
    salida = preguntar("¿el plazo de devolución también cubre lo refrigerado?", cliente)
    assert salida["regla"]["exclusion"].startswith("FRG:POL-DEV")
    dicho = " ".join(a["texto"] for a in salida["afirmaciones"])
    assert "quedan excluidos de devolución" in dicho
    assert salida["regla"]["exclusion"] in {c for a in salida["afirmaciones"] for c in a["citas"]}
