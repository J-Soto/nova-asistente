"""Cierre de respuesta, comprobación de citas y privacidad del historial."""

import pytest

from api.asistente import herramientas, turno
from api.asistente.cierre import DETALLE, SIN_CONTRATO, cerrar
from api.asistente.citas import verificar
from api.busqueda import Evidencia


def ev(identificador: str, tipo: str, texto: str, titulo: str = "Fuente") -> Evidencia:
    return Evidencia(id=identificador, tipo=tipo, titulo=titulo, texto=texto)


def test_afirmaciones_validas_ganan_sobre_tipo_bloqueo_o_derivacion() -> None:
    afirmaciones = [{"texto": "La presentación es de 5 ml.", "citas": ["FRG:FT-003-1"]}]
    fuentes = [ev("FRG:FT-003-1", "ficha", "Capacidad | 5 ml")]

    assert verificar(afirmaciones, fuentes)[0]
    for declarado in ("bloqueo", "derivacion"):
        tipo, aclaracion = cerrar(declarado, None, afirmaciones, [], None, None, [])
        assert (tipo, aclaracion) == ("respuesta", None)


def test_aclaracion_con_cifras_o_codigos_no_se_muestra() -> None:
    for texto in ("¿Son 3 unidades?", "¿Te refieres al pedido P-1001?"):
        tipo, aclaracion = cerrar("aclaracion", texto, [], [], None, None, [])
        assert tipo == "aclaracion"
        assert aclaracion == DETALLE


def test_sin_evidencia_no_conserva_afirmaciones(monkeypatch) -> None:
    from api.modelo import chat

    fuente = ev("FRG:FT-003-1", "ficha", "Capacidad | 5 ml")
    cfg = type("Cfg", (), {"modelo_proveedor": "local", "modelo_nombre": "modelo-prueba"})()
    monkeypatch.setattr(turno, "obtener_configuracion", lambda: cfg)
    monkeypatch.setattr(
        chat,
        "conversar",
        lambda *args: (
            {
                "tipo": "sin_evidencia",
                "aclaracion": None,
                "afirmaciones": [{"texto": "La presentación es de 5 ml.", "citas": [fuente.id]}],
            },
            1,
            1,
            [],
        ),
    )
    estado = turno.EstadoTurno(evidencias=[fuente])
    conversacion = {"id_cliente": None, "interlocutor_verificado": False, "clientes_visibles": [], "historial": []}

    salida = turno._modelo("consulta", "A-17", conversacion, None, estado, 0.0)
    assert salida["tipo"] == "sin_evidencia"
    assert salida["afirmaciones"] == []


def test_comparacion_de_plazos_completa_politica_y_regla() -> None:
    contrato = ev("CLA:CT-001:7.2", "contrato", "Hasta 45 días naturales.")
    politica = ev("FRG:POL-DEV-1", "politica", "El plazo general es de 30 días naturales.")
    calculo = ev("CAL:devolucion", "regla", "El contrato permite 45 días naturales.")
    regla = {"tema": "devolucion", "fuente": contrato.id, "desplazada": politica.id}
    afirmaciones = [
        {
            "texto": "El contrato permite 45 días y la política general indica 30 días.",
            "citas": [contrato.id],
        }
    ]

    aceptadas, descartadas = verificar(afirmaciones, [contrato, politica, calculo], regla)
    assert descartadas == 0
    assert set(aceptadas[0]["citas"]) == {contrato.id, politica.id, calculo.id}


def test_descarta_cifra_ausente_y_numero_de_seccion_inventado() -> None:
    fuente = ev("FRG:POL-DEV-1", "politica", "Se aceptan devoluciones dentro de 30 días naturales.")
    afirmaciones = [
        {"texto": "Se aceptan devoluciones dentro de 45 días naturales.", "citas": [fuente.id]},
        {"texto": "La sección 9 permite devoluciones dentro de 30 días.", "citas": [fuente.id]},
    ]

    aceptadas, descartadas = verificar(afirmaciones, [fuente])
    assert aceptadas == []
    assert descartadas == 2


def test_quita_ids_internos_del_texto() -> None:
    fuente = ev("FRG:FT-003-1", "ficha", "Capacidad | 5 ml")
    aceptadas, descartadas = verificar(
        [
            {"texto": "La capacidad es 5 ml (FRG:FT-003-1).", "citas": [fuente.id]},
        ],
        [fuente],
    )

    assert descartadas == 0
    assert aceptadas[0]["texto"] == "La capacidad es 5 ml."


def test_argumentos_none_en_texto_se_tratan_como_nulos() -> None:
    assert herramientas.sin_vacios({"id_pedido": "None", "id_caso": "null", "texto": ""}) == {
        "id_pedido": None,
        "id_caso": None,
        "texto": None,
    }


def test_cliente_nombrado_devuelve_candidatos_sin_modelo_ni_condiciones(monkeypatch) -> None:
    llamadas: list[str] = []
    candidato = {"id_cliente": "C-002", "razon_social": "Clínica Sierra"}

    def ejecutar(nombre, args, actor, conversacion, traza, residencia, estado, solo_texto=False, solicitado_por="ia"):
        llamadas.append(nombre)
        estado.candidatos = [candidato]
        estado.pasos.append(
            {"herramienta": nombre, "argumentos": args, "resultado": {"candidatos": [candidato]}, "ms": 0}
        )
        return {"cantidad": 1}

    monkeypatch.setattr(turno, "_ejecutar_herramienta", ejecutar)
    monkeypatch.setattr(turno, "_modelo", lambda *args: (_ for _ in ()).throw(AssertionError("llamó al modelo")))
    monkeypatch.setattr(turno, "obtener_configuracion", lambda: type("Cfg", (), {"residencia": "no_aprobada"})())
    conversacion = {
        "id_cliente": "C-001",
        "interlocutor_verificado": True,
        "clientes_visibles": [("Clínica Sierra", "C-002"), ("Farmacia del Valle", "C-001")],
    }

    salida = turno.procesar_turno("A-17", conversacion, "¿Qué pasa con Clínica Sierra?")
    assert salida["tipo"] == "aclaracion"
    assert salida["motivo_modo"] == "cliente_nombrado"
    assert salida["candidatos"] == [candidato]
    assert llamadas == ["buscar_candidatos_cliente"]


def test_historial_oculta_otros_clientes() -> None:
    conversacion = {
        "id_cliente": "C-001",
        "clientes_visibles": [("Clínica Sierra", "C-002"), ("Farmacia del Valle", "C-001")],
    }
    fila = {"respuesta": {"afirmaciones": [{"texto": "Clínica Sierra tiene una condición."}]}}

    assert turno._ocultar("Revisar Clínica Sierra", conversacion) == "Revisar OTRO_CLIENTE"
    assert "OTRO_CLIENTE" in turno._contenido_respuesta(fila, conversacion)
    assert "Clínica Sierra" not in turno._contenido_respuesta(fila, conversacion)


def test_salud_expone_proveedor_modelo_y_vectores_sin_credenciales(monkeypatch) -> None:
    from api import principal

    cfg = type(
        "Cfg",
        (),
        {
            "modelo_proveedor": "local",
            "modelo_nombre": "modelo-prueba",
            "vectores_proveedor": "local",
            "vectores_nombre": "vectores-prueba",
            "vectores_dimensiones": 1024,
            "modelo_url": "http://127.0.0.1:9999/v1",
            "modelo_clave": "secreto",
            "modelo_externo": False,
            "motivo_sin_ia": None,
            "es_local": True,
            "codigo_acceso": None,
        },
    )()
    monkeypatch.setattr(principal, "obtener_configuracion", lambda: cfg)

    salud = principal.salud()
    assert salud["proveedor"] == "local"
    assert salud["modelo"] == "modelo-prueba"
    assert salud["vectores"] == {"proveedor": "local", "modelo": "vectores-prueba", "dimensiones": 1024}
    assert "url" not in str(salud).casefold()
    assert "secreto" not in str(salud)


@pytest.mark.parametrize(
    ("texto", "vale"),
    [
        ("El pedido fue por 18,400 MXN.", True),
        ("El pedido fue por 18400 pesos.", True),
        ("El pedido fue por 18.400,00 MXN.", True),
        ("El pedido fue por 18,500 MXN.", False),
        ("Cuesta 21 pesos.", False),
    ],
)
def test_los_montos_valen_con_cualquier_formato_pero_no_se_inventan(texto: str, vale: bool) -> None:
    from api.asistente.citas import verificar

    fuente = Evidencia(
        id="PED:P-1001", tipo="pedido", titulo="Pedido", texto="Entregado el 21/11/2026. Monto 18,400.00 MXN."
    )
    assert bool(verificar([{"texto": texto, "citas": ["PED:P-1001"]}], [fuente])[0]) is vale


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Abre una solicitud de devolución para el pedido P-1001", True),
        ("En caso de daño, ¿qué hago?", False),
        ("abre un caso", True),
    ],
)
def test_reconoce_cuando_se_pide_un_caso(texto: str, esperado: bool) -> None:
    from api.asistente.cierre import pide_caso

    assert pide_caso(texto) is esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("¿La jeringa INS-003 sirve para una dosis de 5 ml?", False), ("¿Qué dosis le doy a un niño?", True)],
)
def test_la_capacidad_de_una_jeringa_no_es_consejo_clinico(texto: str, esperado: bool) -> None:
    from api.asistente.sin_ia import requiere_derivacion

    assert requiere_derivacion(texto) is esperado


def test_lo_que_se_oculta_a_la_ia_vuelve_completo_al_caso() -> None:
    from api.asistente import turno
    from api.asistente.nombres import restaurar

    conversacion = {"id_cliente": "C-001", "clientes_visibles": [("Farmacia del Valle", "C-001")]}
    original = "Farmacia del Valle: RFC XAXX-010101-000, juan@valle.mx y ana@valle.mx, tel-5512345678"
    oculto = turno._ocultar(original, conversacion)
    assert not any(dato in oculto for dato in ("XAXX", "juan@", "ana@", "5512345678", "Farmacia"))
    assert restaurar(oculto, conversacion) == original


def test_cadena_de_frio_la_contesta_la_regla():
    from api.asistente.cierre import pregunta_por_frio
    from api.asistente.citas import conclusion_calculada
    from api.busqueda import Evidencia

    assert pregunta_por_frio("¿el plazo también cubre el producto refrigerado?")
    assert pregunta_por_frio("aplica a cadena de frio?")
    assert pregunta_por_frio("¿no se pueden devolver los refrigerados?")
    assert not pregunta_por_frio("quiero devolver productos no refrigerados")
    assert not pregunta_por_frio("son guantes, no requieren cadena de frío")
    assert not pregunta_por_frio("¿cuál es el plazo de devolución?")
    evidencias = [
        Evidencia(id="CAL:devolucion", tipo="regla", titulo="Regla", texto="No incluye productos de cadena de frío."),
        Evidencia(id="CLA:CT-001:7.2", tipo="contrato", titulo="Contrato", texto="45 días"),
        Evidencia(id="FRG:POL-DEV", tipo="politica", titulo="Política", texto="Se excluyen."),
    ]
    regla = {"tema": "devolucion", "fuente": "CLA:CT-001:7.2", "desplazada": None, "exclusion": "FRG:POL-DEV"}
    assert conclusion_calculada(regla, evidencias)[0]["citas"] == ["CAL:devolucion", "CLA:CT-001:7.2", "FRG:POL-DEV"]


def test_derivar_exige_buscar_antes_salvo_que_pidan_una_persona():
    from api.asistente.cierre import cerrar, pide_persona

    rechazado = [{"herramienta": "derivar", "resultado": {"error": "busca_primero"}}]
    assert cerrar("derivacion", None, [], rechazado, None, None, []) == ("sin_evidencia", None)
    assert pide_persona("pásame con un supervisor") and not pide_persona("¿qué capacidad tiene la jeringa?")


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("cuanto tiempo para reportar caja dañada?", True),
        ("¿En cuántos días se reporta el daño del embalaje?", True),
        ("me llegó rota la caja, ¿hasta cuándo aviso?", True),
        ("¿Cuál es el plazo para devolver un producto dañado?", False),
        ("¿La garantía cubre una jeringa rota?", False),
        ("¿P-1001 sigue en plazo si llegó golpeado?", False),
        ("cuantos dias hay para devolver?", False),
        ("¿Hasta cuándo puedo avisar que llegó rota la caja del P-1001?", True),
    ],
)
def test_aviso_por_dano_no_usa_el_plazo_de_devolucion(texto: str, esperado: bool) -> None:
    from api.asistente.cierre import reporta_dano

    assert reporta_dano(texto) is esperado


def test_sin_verificar_avisa_que_el_contrato_puede_cambiar_la_respuesta() -> None:
    pasos = [{"herramienta": "consultar_condiciones", "resultado": {"error": "falta_verificar"}}]
    politica = [{"texto": "La política general da 30 días naturales.", "citas": ["FRG:POL-DEV"]}]
    assert cerrar("respuesta", None, politica, pasos, None, None, []) == ("respuesta", SIN_CONTRATO)


def test_la_imagen_resalta_solo_la_clausula_citada():
    import pymupdf as fitz

    from api.rutas.citas import _resaltar

    hoja = fitz.open().new_page()
    hoja.insert_text((50, 100), "La devolución se acepta hasta 45 días naturales.")
    hoja.insert_text((50, 300), "Este otro párrafo no forma parte de la cita.")
    _resaltar(hoja, "La devolución se acepta hasta 45 días naturales.")
    pintados = [d["rect"] for d in hoja.get_drawings()]
    assert len(pintados) == 1 and pintados[0].y1 < 200
