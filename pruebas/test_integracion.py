from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


def _puerto_libre() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_integracion_http_completa(base_de_prueba, cliente_http, tmp_path, monkeypatch) -> None:
    from api import casos
    from api.nucleo.config import obtener_configuracion
    from api.nucleo.db import conexion_admin, sesion_app
    from pipeline.documentos import cargar_documentos

    configuracion = obtener_configuracion()
    monkeypatch.setattr(configuracion, "modelo_proveedor", "falso")

    cargar_documentos()

    puerto = _puerto_libre()
    crm_sqlite = tmp_path / "crm.sqlite"
    entorno = os.environ.copy()
    entorno["CRM_SQLITE"] = str(crm_sqlite)
    entorno["CRM_CLAVE"] = "clave-integracion"
    proceso = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "dynamics_simulado.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(puerto),
            "--log-level",
            "error",
        ],
        cwd=APP,
        env=entorno,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url_anterior, clave_anterior = configuracion.crm_url, configuracion.crm_clave
    configuracion.crm_url = f"http://127.0.0.1:{puerto}"
    configuracion.crm_clave = "clave-integracion"
    try:
        for _ in range(100):
            if proceso.poll() is not None:
                raise RuntimeError("Dynamics simulado terminó al iniciar")
            try:
                respuesta = httpx.get(
                    configuracion.crm_url + "/control", headers={"X-Clave": configuracion.crm_clave}, timeout=0.2
                )
                if respuesta.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise RuntimeError("Dynamics simulado no abrió el puerto")

        agente = cliente_http("A-17")
        creada = agente.post("/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True})
        assert creada.status_code == 200
        conversacion = creada.json()["id_conversacion"]

        detalle = agente.get("/api/ingesta/documentos/FT-001")
        assert detalle.status_code == 200
        fragmento = detalle.json()["fragmentos"][0]["id_fragmento"]
        cita = agente.get(f"/api/citas/FRG:{fragmento}", params={"conversacion": conversacion})
        assert cita.status_code == 200
        imagen = agente.get(cita.json()["imagen"])
        assert imagen.status_code == 200
        assert imagen.headers["content-type"].startswith("image/png")
        assert imagen.content.startswith(b"\x89PNG\r\n\x1a\n")

        pedido = agente.get(f"/api/pedidos/P-1001?conversacion={conversacion}")
        assert pedido.status_code == 200
        assert pedido.json()["id_pedido"] == "P-1001"

        propuesta_http = agente.get(f"/api/conversaciones/{conversacion}")
        assert propuesta_http.status_code == 200
        with sesion_app("A-17", "C-001") as con:
            borrador = casos.proponer(
                con, propuesta_http.json(), uuid4(), "crear", "producto", "Empaque dañado al recibir", "P-1001", None
            )
        id_operacion = borrador["id_operacion"]
        query = {"conversacion": conversacion}
        editada = agente.patch(
            f"/api/borradores/{id_operacion}",
            params=query,
            json={
                "huella": borrador["huella"],
                "cambios": {"descripcion": "Empaque dañado al recibir, reportado por la sucursal."},
            },
        )
        assert editada.status_code == 200
        huella = editada.json()["huella"]

        incierta = agente.post(
            f"/api/borradores/{id_operacion}/confirmaciones",
            params=query,
            json={"huella": huella, "simular_corte": True},
        )
        assert incierta.status_code == 202
        assert incierta.json()["estado"] == "incierto"
        conciliada = agente.post(f"/api/borradores/{id_operacion}/conciliar", params=query)
        assert conciliada.status_code == 200
        assert conciliada.json()["estado"] == "creado"
        repetida = agente.post(
            f"/api/borradores/{id_operacion}/confirmaciones",
            params=query,
            json={"huella": huella, "simular_corte": False},
        )
        assert repetida.status_code == 200
        control = agente.get("/api/crm/control")
        assert control.status_code == 200
        assert sum(caso["id_externo"] == id_operacion for caso in control.json()) == 1

        otro_agente = cliente_http("A-28")
        ajena = otro_agente.get(f"/api/conversaciones/{conversacion}")
        inexistente = otro_agente.get(f"/api/conversaciones/{uuid4()}")
        assert ajena.status_code == inexistente.status_code == 404
        assert ajena.json() == inexistente.json()

        with conexion_admin().connection() as con:
            clausula = con.execute("SELECT id_clausula FROM clausula WHERE id_contrato='CT-002'").fetchone()
        assert clausula is not None
        cliente = cliente_http("V-001")
        conversacion_cliente = cliente.post(
            "/api/conversaciones", json={"id_cliente": "C-001", "interlocutor_verificado": True}
        )
        assert conversacion_cliente.status_code == 200
        protegida = cliente.get(
            f"/api/citas/CLA:{clausula['id_clausula']}",
            params={"conversacion": conversacion_cliente.json()["id_conversacion"]},
        )
        assert protegida.status_code == 404
    finally:
        configuracion.crm_url, configuracion.crm_clave = url_anterior, clave_anterior
        if proceso.poll() is None:
            proceso.terminate()
        proceso.wait(timeout=10)


def test_la_demo_da_lo_mismo_una_semana_despues(base_de_prueba) -> None:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from api.nucleo.db import sesion_ingesta
    from pipeline.erp import cargar_erp

    def dias_desde_entrega(hoy) -> int:
        with sesion_ingesta() as con:
            fila = con.execute("SELECT fecha_entrega_real FROM pedido WHERE id_pedido='P-1001'").fetchone()
        return (hoy.date() - fila["fecha_entrega_real"]).days

    ahora = datetime.now(ZoneInfo("America/Mexico_City"))
    try:
        for dias in (0, 1, 7):
            momento = ahora + timedelta(days=dias)
            cargar_erp(momento)
            assert dias_desde_entrega(momento) == 40
    finally:
        cargar_erp()
    assert dias_desde_entrega(ahora) == 40
