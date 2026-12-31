from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from api.asistente import precedencia, turno
from api.asistente.citas import verificar
from api.busqueda import Evidencia
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import reiniciar_operacion, sesion_ingesta


@pytest.fixture(scope="module")
def datos(base_de_prueba) -> None:
    from pipeline.documentos import cargar_documentos
    from pipeline.erp import cargar_erp

    reiniciar_operacion()
    cargar_documentos()
    cargar_erp()


def preguntar(
    cliente_http, texto: str, *, actor: str = "A-17", cliente: str = "C-001", verificado: bool = True
) -> dict:
    cfg = obtener_configuracion()
    cfg.modelo_proveedor, cfg.limite_turnos_minuto = "ninguno", 1000
    with cliente_http(actor) as http:
        hilo = http.post(
            "/api/conversaciones", json={"id_cliente": cliente, "interlocutor_verificado": verificado}
        ).json()
        return http.post(f"/api/conversaciones/{hilo['id_conversacion']}/turnos", json={"texto": texto}).json()


def test_la_garantia_se_calcula_en_meses_de_calendario() -> None:
    assert precedencia.vencimiento(date(2026, 1, 31), 1, "meses") == date(2026, 2, 28)
    assert precedencia.vencimiento(date(2026, 11, 20), 12, "meses") == date(2027, 11, 20)
    assert precedencia._parametros("Plazo de 45 dias") == {"plazo": 45, "unidad": "dias"}


def test_garantia_de_un_pedido_dice_si_sigue_en_plazo(datos, cliente_http) -> None:
    regla = preguntar(cliente_http, "¿La garantía del pedido P-1001 sigue vigente?")["regla"]
    assert (regla["unidad"], regla["dentro_del_plazo"], regla["dias_transcurridos"]) == ("meses", True, 40)


def test_sin_ia_tambien_encuentra_el_pedido_dentro_de_la_frase(datos, cliente_http) -> None:
    salida = preguntar(cliente_http, "¿En qué estado va el P-1002? Necesito contestar ya.")
    assert salida["tipo"] == "respuesta" and "en ruta" in salida["afirmaciones"][0]["texto"]


def test_un_pedido_sin_entregar_no_esta_fuera_de_plazo(datos, cliente_http) -> None:
    salida = preguntar(cliente_http, "¿Puedo pedir la devolución del P-1002?")
    assert salida["regla"]["dentro_del_plazo"] is None and salida["regla"]["sin_entrega"]
    assert "todavía no corre" in salida["afirmaciones"][0]["texto"]


def test_caja_danada_con_pedido_tambien_dice_su_plazo_de_aviso(datos, cliente_http) -> None:
    salida = preguntar(
        cliente_http, "El P-1001 llegó con la caja dañada, ¿cuánto tenemos para reportarlo y pedir la devolución?"
    )
    textos = " ".join(a["texto"] for a in salida["afirmaciones"])
    assert "45 días naturales" in textos and "5 días naturales" in textos


@pytest.mark.parametrize(
    ("frase", "se_descarta"),
    [
        ("No se aceptan devoluciones dentro de los 30 días naturales.", 1),
        ("Se aceptan devoluciones hasta noventa días naturales.", 1),
        ("Se aceptan devoluciones dentro de los treinta días naturales.", 0),
    ],
)
def test_una_cita_no_respalda_lo_contrario(frase: str, se_descarta: int) -> None:
    fuente = Evidencia(
        id="FRG:X",
        tipo="politica",
        titulo="Política",
        texto="Se aceptan devoluciones dentro de los 30 días naturales desde la recepción.",
    )
    assert verificar([{"texto": frase, "citas": ["FRG:X"]}], [fuente])[1] == se_descarta


def test_no_se_puede_dar_permiso_para_congelar() -> None:
    ficha = Evidencia(
        id="FRG:Y", tipo="ficha", titulo="Ficha", texto="Almacenamiento | 2 °C a 8 °C\nCongelación | No congelar"
    )
    assert verificar([{"texto": "Sí se puede congelar.", "citas": ["FRG:Y"]}], [ficha])[1] == 1
    assert verificar([{"texto": "No se debe congelar.", "citas": ["FRG:Y"]}], [ficha])[1] == 0


def test_varias_consultas_a_la_vez_respetan_el_limite(datos) -> None:
    reiniciar_operacion()
    obtener_configuracion().limite_turnos_minuto = 3

    def intentar(_: int) -> bool:
        try:
            with turno.reservar_turno("A-28"):
                import time

                time.sleep(0.5)
            return True
        except turno.ErrorNova:
            return False

    with ThreadPoolExecutor(8) as grupo:
        assert sum(grupo.map(intentar, range(8))) == 3
    assert turno._en_curso["A-28"] == 0


def test_los_datos_personales_no_salen_hacia_el_modelo() -> None:
    conversacion = {"id_cliente": None, "clientes_visibles": []}
    texto = turno._ocultar(
        "Soy Ana, ana.ruiz@valle.mx, cel +52 55 1234 5678, RFC RUAA800101AB1. Pedido P-1001, INS-002, 18400.00",
        conversacion,
    )
    assert "[correo]" in texto and "[teléfono]" in texto and "[RFC]" in texto
    assert "P-1001" in texto and "INS-002" in texto and "18400.00" in texto


def test_la_copia_del_erp_actualiza_todo_el_pedido(datos, monkeypatch) -> None:
    from pipeline import erp

    leer = erp._leer

    def con_cambio(nombre: str) -> list[dict[str, str]]:
        filas = leer(nombre)
        if nombre == "pedidos.csv":
            next(f for f in filas if f["id_pedido"] == "P-1002").update(estatus="cancelado", monto="99.50")
        return filas

    monkeypatch.setattr(erp, "_leer", con_cambio)
    erp.cargar_erp()
    with sesion_ingesta() as con:
        fila = con.execute("SELECT estatus, monto FROM pedido WHERE id_pedido='P-1002'").fetchone()
    monkeypatch.undo()
    erp.cargar_erp()
    assert (fila["estatus"], str(fila["monto"])) == ("cancelado", "99.50")


def test_publicada_nadie_puede_reiniciar_la_demo(datos, cliente_http) -> None:
    obtener_configuracion().direccion = "0.0.0.0"
    with cliente_http("A-17") as http:
        assert http.get("/api/salud").json()["permite_reiniciar"] is False
        assert http.post("/api/demo/reiniciar").status_code == 404


def test_un_identificador_mal_escrito_no_da_error_interno(datos, cliente_http) -> None:
    with cliente_http("A-17") as http:
        assert http.get("/api/pedidos/P-1001?conversacion=x").status_code == 422
        assert http.get("/api/borradores/x?conversacion=x").status_code == 422


@pytest.mark.parametrize(
    "frase",
    [
        "Se dañó la caja del P-1001. ¿Puedo devolverlo?",
        "El P-1001 llegó roto. ¿Lo devuelvo?",
        "Se rompieron los guantes del P-1001, quieren regresarlos",
        "El P-1001 llegó golpeado y lo quieren devolver",
    ],
)
def test_el_dano_y_la_devolucion_se_reconocen_en_cualquier_conjugacion(datos, cliente_http, frase: str) -> None:
    textos = " ".join(a["texto"] for a in preguntar(cliente_http, frase)["afirmaciones"])
    assert "45 días naturales" in textos and "5 días naturales" in textos


def test_un_refrigerado_esta_excluido_y_un_cancelado_no_tiene_plazo(datos, cliente_http) -> None:
    excluido = preguntar(cliente_http, "¿Puedo pedir la devolución del P-1006?")
    assert (excluido["regla"]["estado"], excluido["regla"]["dentro_del_plazo"]) == ("excluido", None)
    assert excluido["regla"]["fuente"].startswith("FRG:POL-DEV") and "30 días" not in str(excluido["afirmaciones"])
    cancelado = preguntar(cliente_http, "¿Puedo devolver el P-1005?", cliente="C-002")
    assert cancelado["regla"]["dentro_del_plazo"] is None and "cancelado" in cancelado["afirmaciones"][0]["texto"]


@pytest.mark.parametrize(
    "frase",
    [
        "Hubo una reacción adversa, ¿qué dice el contrato?",
        "Tuvo una reacción alérgica con los guantes, ¿puede devolver el P-1001?",
        "Un paciente de Clínica Sierra se intoxicó",
        "Lo hospitalizaron después de usar el producto",
    ],
)
def test_la_seguridad_de_una_persona_va_antes_que_todo(datos, cliente_http, frase: str) -> None:
    for verificado in (True, False):
        salida = preguntar(cliente_http, frase, verificado=verificado)
        assert (salida["tipo"], salida["evidencias"]) == ("derivacion", []), verificado


def test_dos_pedidos_en_una_pregunta_no_mezclan_sus_plazos(datos, cliente_http) -> None:
    salida = preguntar(cliente_http, "¿Puedo devolver el P-1001 y el P-1002?")
    assert (salida["tipo"], salida["motivo_modo"], salida["regla"]) == ("aclaracion", "un_pedido_a_la_vez", None)


@pytest.mark.parametrize(
    ("fuente", "bien", "al_reves"),
    [
        (
            "Temperatura máxima durante el transporte | 8 °C",
            "La temperatura máxima de transporte es de 8 °C.",
            "La temperatura mínima durante el transporte es de 8 °C.",
        ),
        (
            "Se aceptan devoluciones dentro de los 30 días naturales desde la recepción.",
            "Hay 30 días naturales desde la recepción para devolver.",
            "Se acepta después de los 30 días.",
        ),
        (
            "El producto debe conservar el empaque cerrado y sin uso.",
            "El empaque debe estar cerrado.",
            "El empaque debe estar abierto.",
        ),
    ],
)
def test_una_cifra_correcta_con_la_condicion_opuesta_se_descarta(fuente: str, bien: str, al_reves: str) -> None:
    evidencia = [Evidencia(id="FRG:Z", tipo="ficha", titulo="Fuente", texto=fuente)]
    assert verificar([{"texto": bien, "citas": ["FRG:Z"]}], evidencia)[1] == 0
    assert verificar([{"texto": al_reves, "citas": ["FRG:Z"]}], evidencia)[1] == 1


@pytest.mark.parametrize(
    "telefono",
    ["+52 (55) 1234-5678", "(55) 1234 5678", "55 1234 5678", "+51 999 888 777", "55-1234-5678", "5512345678"],
)
def test_los_telefonos_se_ocultan_en_cualquier_formato(telefono: str) -> None:
    texto = turno._ocultar(
        f"Llámame al {telefono}, por el P-1001 de 45 días", {"id_cliente": None, "clientes_visibles": []}
    )
    assert texto == "Llámame al [teléfono], por el P-1001 de 45 días"


def test_la_auditoria_distingue_lo_que_pidio_la_ia(datos, cliente_http) -> None:
    traza = preguntar(cliente_http, "P-1001")["traza"]
    with cliente_http("A-17") as http:
        eventos = {e["evento"]: e["solicitado_por"] for e in http.get(f"/api/auditoria/{traza}").json()}
    assert eventos["herramienta_asistente"] == "sistema"


def test_sin_permiso_de_legal_no_sale_ningun_texto(datos, monkeypatch) -> None:
    from api.modelo import vectores
    from pipeline.documentos import completar_vectores

    cfg = obtener_configuracion()
    cfg.vectores_proveedor, cfg.vectores_clave, cfg.residencia = "gemini", "clave", "no_aprobada"
    monkeypatch.setattr(vectores, "OpenAI", lambda **_: pytest.fail("se preparó un envío"))
    with sesion_ingesta() as con:
        assert completar_vectores(con) == 0
    for es_pregunta in (True, False):
        with pytest.raises(ValueError, match="RESIDENCIA"):
            vectores.vectorizar(["texto"], es_pregunta=es_pregunta)


def test_una_cifra_dudosa_no_se_cita_y_la_audiencia_se_actualiza_sin_cambiar_el_archivo(datos, monkeypatch) -> None:
    from api.busqueda import buscar
    from pipeline import documentos

    with sesion_ingesta() as con:
        antes = [e.id for e in buscar(con, "guantes de nitrilo", con_vector=False)]
        con.execute(
            "UPDATE fragmento SET parametros = parametros || '{\"revisar\": true}' WHERE id_fragmento=%s",
            (antes[0][4:],),
        )
        despues = [e.id for e in buscar(con, "guantes de nitrilo", con_vector=False)]
        con.execute("UPDATE fragmento SET parametros = parametros - 'revisar' WHERE id_fragmento=%s", (antes[0][4:],))
    assert antes[0] not in despues
    leer = documentos._leer_manifiesto
    monkeypatch.setattr(
        documentos,
        "_leer_manifiesto",
        lambda: [{**m, "audiencia": "agentes"} if m["id"] == "FT-001" else m for m in leer()],
    )
    with sesion_ingesta() as con:
        assert documentos.procesar_documento(con, "FT-001")["estado"] == "sin_cambios"
        assert (
            con.execute("SELECT audiencia FROM documento WHERE id_documento='FT-001'").fetchone()["audiencia"]
            == "agentes"
        )
        monkeypatch.undo()
        documentos.procesar_documento(con, "FT-001")
        assert (
            con.execute("SELECT audiencia FROM documento WHERE id_documento='FT-001'").fetchone()["audiencia"]
            == "todos"
        )


@pytest.mark.parametrize(
    ("minutos", "frescura", "afirma"), [(6, "reciente", True), (45, "atrasada", True), (300, "vencida", False)]
)
def test_un_dato_viejo_del_erp_avisa_y_despues_deja_de_afirmarse(
    datos, cliente_http, minutos: int, frescura: str, afirma: bool
) -> None:
    with sesion_ingesta() as con:
        con.execute(
            "UPDATE pedido SET corte_origen = now() - make_interval(mins => %s) WHERE id_pedido='P-1002'", (minutos,)
        )
    try:
        texto = preguntar(cliente_http, "¿En qué estado va el P-1002?")["afirmaciones"][0]["texto"]
        assert ("en ruta" in texto) is afirma and ("30 minutos" in texto) is (frescura == "atrasada")
        plazo = preguntar(cliente_http, "¿Puedo devolver el P-1002?")["afirmaciones"][0]["texto"]
        assert ("confirma en el ERP" in plazo) is not afirma
        with cliente_http("A-17") as http:
            hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001"}).json()["id_conversacion"]
            pedido = http.get(f"/api/pedidos/P-1002?conversacion={hilo}").json()
        assert (pedido["frescura"], pedido["estatus"]) == (frescura, "en ruta" if afirma else None)
    finally:
        with sesion_ingesta() as con:
            con.execute("UPDATE pedido SET corte_origen = now() - interval '6 minutes' WHERE id_pedido='P-1002'")


def test_un_cliente_se_encuentra_por_codigo_pero_solo_en_la_region(datos, cliente_http) -> None:
    with cliente_http("A-17") as http:
        assert [c["id_cliente"] for c in http.get("/api/clientes?texto=c-002").json()] == ["C-002"]
        assert http.get("/api/clientes?texto=C-003").json() == []
    salida = preguntar(cliente_http, "¿Qué le toca a C-002?")
    assert (salida["motivo_modo"], [c["id_cliente"] for c in salida["candidatos"]]) == ("cliente_nombrado", ["C-002"])


def test_si_cambia_solo_el_pdf_tambien_cambia_su_imagen(datos, monkeypatch, tmp_path) -> None:
    import shutil

    from pipeline import documentos

    def imagen(con) -> bytes:
        fila = con.execute(
            "SELECT p.imagen FROM pagina p JOIN documento_version v USING(id_version) WHERE v.id_documento='POL-DEV' AND v.vigente AND p.numero=1"
        ).fetchone()
        return (obtener_configuracion().datos_dir / "imagenes" / fila["imagen"]).read_bytes()

    carpeta = tmp_path / "documentos"
    shutil.copytree(documentos.CARPETA, carpeta)
    shutil.copy(carpeta / "pol-gar.pdf", carpeta / "pol-dev.pdf")
    with sesion_ingesta() as con:
        antes = imagen(con)
        with monkeypatch.context() as cambio:
            cambio.setattr(documentos, "CARPETA", carpeta)
            assert documentos.procesar_documento(con, "POL-DEV")["estado"] == "publicado"
            assert imagen(con) != antes
        documentos.procesar_documento(con, "POL-DEV")
        assert imagen(con) == antes


@pytest.mark.parametrize(
    ("fuente", "frase"),
    [
        ("Almacenamiento | 2 °C a 8 °C", "Conservar entre -8 °C y -2 °C."),
        ("Vida útil | 24 meses", "La vida útil es de 24 años."),
        ("Se aceptan devoluciones dentro de 30 días.", "Se aceptan devoluciones dentro de doscientos días."),
        ("Se aceptan devoluciones dentro de 30 días.", "Se aceptan devoluciones dentro de 30 semanas."),
        ("No congelar. Conservar entre 2 °C y 8 °C.", "Se puede congelar sin restricciones."),
        (
            "La recepción de una solicitud no constituye por sí misma una aprobación de devolución.",
            "La devolución está aprobada y autorizada de inmediato.",
        ),
    ],
)
def test_el_verificador_rechaza_signo_unidad_cantidad_y_permiso_falsos(fuente: str, frase: str) -> None:
    evidencia = [Evidencia(id="FRG:V", tipo="ficha", titulo="Fuente", texto=fuente)]
    assert verificar([{"texto": frase, "citas": ["FRG:V"]}], evidencia)[1] == 1


def test_cada_plazo_se_atribuye_a_su_fuente() -> None:
    fuentes = [
        Evidencia(
            id="CLA:1", tipo="contrato", titulo="Contrato", texto="La devolución se acepta hasta 45 días naturales."
        ),
        Evidencia(
            id="FRG:2", tipo="politica", titulo="Política", texto="Se aceptan devoluciones dentro de 30 días naturales."
        ),
    ]
    citas = ["CLA:1", "FRG:2"]
    assert (
        verificar([{"texto": "El contrato da 45 días y la política general 30 días.", "citas": citas}], fuentes)[1] == 0
    )
    assert (
        verificar([{"texto": "El contrato da 30 días y la política general 45 días.", "citas": citas}], fuentes)[1] == 1
    )


def test_un_pedido_que_no_existe_no_recibe_el_plazo_general(datos, cliente_http) -> None:
    salida = preguntar(cliente_http, "¿Puedo devolver P-9999?")
    assert (salida["tipo"], salida["afirmaciones"]) == ("sin_evidencia", []) and "No encuentro ese pedido" in salida[
        "aclaracion"
    ]


def test_pedir_una_persona_funciona_sin_ia(datos, cliente_http) -> None:
    assert preguntar(cliente_http, "Quiero hablar con una persona.")["tipo"] == "derivacion"
    assert preguntar(cliente_http, "¿Cuántos guantes trae la caja?")["tipo"] == "respuesta"


def test_una_clausula_sigue_en_la_pagina_siguiente_y_no_pierde_plazos_repetidos(tmp_path) -> None:
    import pymupdf

    from pipeline.contratos import extraer

    ruta = tmp_path / "contrato.pdf"
    with pymupdf.open() as pdf:
        for numero, lineas in enumerate(
            (
                [("7.2 Devoluciones", 13), ("El plazo es de 45 días.", 10)],
                [
                    ("El empaque debe estar cerrado.", 10),
                    ("8 Garantía de equipos", 13),
                    ("El plazo es de 12 meses.", 10),
                ],
                [("9 Garantía de insumos", 13), ("El plazo es de 24 meses.", 10)],
            ),
            1,
        ):
            pagina = pdf.new_page()
            pagina.insert_text((60, 40), f"Contrato de prueba, página {numero}", fontsize=8)
            for fila, (texto, tamano) in enumerate(lineas):
                pagina.insert_text((60, 200 + 40 * fila), texto, fontsize=tamano)
        pdf.save(ruta)
    clausulas = {c["numero"]: (c["pagina"], c["texto"]) for c in extraer(ruta, "CT", "C-001")}
    assert clausulas == {
        "7.2": (1, "El plazo es de 45 días. El empaque debe estar cerrado."),
        "8": (2, "El plazo es de 12 meses."),
        "9": (3, "El plazo es de 24 meses."),
    }


def test_lo_que_desaparece_del_erp_deja_de_valer(datos, monkeypatch) -> None:
    from pipeline import erp

    leer = erp._leer
    monkeypatch.setattr(
        erp,
        "_leer",
        lambda nombre: [
            f
            for f in leer(nombre)
            if not (
                (nombre == "equivalencias.csv" and f["id_cliente"] == "C-002")
                or (nombre == "pedidos.csv" and f["id_pedido"] == "P-1003")
            )
        ],
    )
    erp.cargar_erp()
    with sesion_ingesta() as con:
        assert (
            con.execute("SELECT estado FROM cliente_equivalencia WHERE id_cliente='C-002'").fetchone()["estado"]
            == "pendiente"
        )
        assert con.execute("SELECT 1 FROM pedido WHERE id_pedido='P-1003'").fetchone() is None
    monkeypatch.undo()
    erp.cargar_erp()
    with sesion_ingesta() as con:
        assert (
            con.execute("SELECT estado FROM cliente_equivalencia WHERE id_cliente='C-002'").fetchone()["estado"]
            == "verificada"
        )


def test_el_limite_diario_es_uno_solo_para_todos_los_perfiles(datos, cliente_http) -> None:
    reiniciar_operacion()
    preguntar(cliente_http, "P-1001")
    obtener_configuracion().limite_turnos_dia = 1
    with pytest.raises(turno.ErrorNova), turno.reservar_turno("A-28"):
        pass


@pytest.mark.parametrize("texto", ["ana@sub.mi-empresa.com", "4111 2222 3333 4444", "012180001234567890"])
def test_correos_largos_tarjetas_y_cuentas_no_llegan_al_modelo(texto: str) -> None:
    salida = turno._ocultar(f"Mi dato es {texto} gracias", {"id_cliente": None, "clientes_visibles": []})
    assert salida in ("Mi dato es [correo] gracias", "Mi dato es [número] gracias")


def test_publicada_lleva_cabeceras_y_no_muestra_su_documentacion(datos, cliente_http) -> None:
    with cliente_http("A-17") as http:
        salud = http.get("/api/salud")
        assert salud.headers["X-Frame-Options"] == "DENY" and salud.headers["Cache-Control"] == "no-store"
        assert "default-src 'self'" in salud.headers["Content-Security-Policy"]
        for ruta in ("/docs", "/redoc", "/openapi.json"):
            assert "swagger" not in http.get(ruta).text.lower() and "openapi" not in http.get(ruta).text.lower()


def test_una_consulta_vacia_o_con_tildes_separadas_se_normaliza(datos, cliente_http) -> None:
    from unicodedata import normalize

    with cliente_http("A-17") as http:
        hilo = http.post("/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True}).json()[
            "id_conversacion"
        ]
        assert http.post(f"/api/conversaciones/{hilo}/turnos", json={"texto": "   "}).status_code == 422
        salida = http.post(
            f"/api/conversaciones/{hilo}/turnos", json={"texto": normalize("NFD", "¿Qué dice Clínica Sierra?")}
        ).json()
    assert salida["motivo_modo"] == "cliente_nombrado"
