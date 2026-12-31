from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


def puerto_libre() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


PORT = puerto_libre()
BD_CRM = APP / ".datos" / "prueba-crm.sqlite"
os.environ["CRM_SQLITE"] = str(BD_CRM)
os.environ["CRM_URL"] = f"http://127.0.0.1:{PORT}"
os.environ["CRM_CLAVE"] = "clave-pruebas"


def iniciar_simulador() -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "dynamics_simulado.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "error",
        ],
        cwd=APP,
        env=os.environ.copy(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("Dynamics simulado terminó al iniciar")
        try:
            if (
                httpx.get(
                    f"http://127.0.0.1:{PORT}/control", headers={"X-Clave": "clave-pruebas"}, timeout=0.2
                ).status_code
                == 200
            ):
                return proc
        except httpx.HTTPError:
            time.sleep(0.05)
    proc.terminate()
    raise RuntimeError("Dynamics simulado no abrió el puerto")


@pytest.fixture(scope="session", autouse=True)
def servidor():
    BD_CRM.unlink(missing_ok=True)
    proceso = iniciar_simulador()
    yield proceso
    if proceso.poll() is None:
        proceso.terminate()
    proceso.wait(timeout=5)
    for _ in range(20):
        try:
            BD_CRM.unlink(missing_ok=True)
            break
        except PermissionError:
            time.sleep(0.05)
    Path(str(BD_CRM) + "-wal").unlink(missing_ok=True)
    Path(str(BD_CRM) + "-shm").unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def estado_limpio(base_de_prueba: dict[str, object]):
    from api.nucleo.db import reiniciar_operacion

    reiniciar_operacion()
    with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", headers={"X-Clave": "clave-pruebas"}, timeout=20) as cli:
        cli.post("/control/reiniciar")


@pytest.fixture
def servicio():
    from api import casos

    return casos


def propuesta(
    servicio: Any,
    *,
    cliente: str = "C-001",
    accion: str = "crear",
    id_caso: str | None = None,
    id_pedido: str | None = "P-1001",
) -> dict[str, Any]:
    from api.nucleo.db import sesion_app

    with sesion_app("A-17", cliente) as con:
        conversacion = con.execute(
            "INSERT INTO conversacion(id_actor,id_cliente) VALUES (%s,%s) RETURNING id_conversacion", ("A-17", cliente)
        ).fetchone()
        return servicio.proponer(
            con,
            {"id_conversacion": conversacion["id_conversacion"], "id_actor": "A-17", "id_cliente": cliente},
            uuid4(),
            accion,
            "producto",
            "Empaque dañado al recibir",
            id_pedido,
            id_caso,
        )


def perfil() -> dict[str, str]:
    from api.nucleo.identidad import Perfil

    return Perfil("A-17", "Laura Méndez", "agente", None, ["Norte"])


def control() -> list[dict[str, Any]]:
    return httpx.get(f"http://127.0.0.1:{PORT}/control", headers={"X-Clave": "clave-pruebas"}).json()


def por_operacion(id_operacion: str) -> list[dict[str, Any]]:
    return [caso for caso in control() if caso["id_externo"] == id_operacion]


def test_creacion_normal(servicio: Any) -> None:
    borrador = propuesta(servicio)
    resultado = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert resultado["estado"] == "creado"
    assert resultado["id_caso"] == "CAS-2004"
    assert len(por_operacion(borrador["id_operacion"])) == 1
    assert len(control()) == 4


def test_al_crear_se_ignora_un_numero_de_caso_inventado(servicio: Any) -> None:
    from api.nucleo.db import sesion_app

    conversacion = propuesta(servicio)["id_operacion"]
    with sesion_app("A-17", "C-001") as con:
        fila = con.execute(
            "SELECT id_conversacion FROM borrador_caso WHERE id_operacion=%s", (conversacion,)
        ).fetchone()
        borrador = servicio.proponer(
            con,
            {"id_conversacion": fila["id_conversacion"], "id_actor": "A-17", "id_cliente": "C-001"},
            uuid4(),
            "crear",
            "devolucion",
            "Ya no los necesita",
            "P-1001",
            "CAS-1001",
        )
        guardado = con.execute(
            "SELECT id_caso, contenido FROM borrador_caso WHERE id_operacion=%s", (borrador["id_operacion"],)
        ).fetchone()
    assert guardado["id_caso"] is None and guardado["contenido"]["id_caso"] is None


def test_actualizar_un_caso_cerrado_no_lo_reabre_ni_borra_lo_anterior(servicio: Any) -> None:
    borrador = propuesta(servicio, cliente="C-002", accion="actualizar", id_caso="CAS-2002", id_pedido=None)
    servicio.confirmar(perfil(), "C-002", borrador["id_operacion"], borrador["huella"], False)
    caso = next(c for c in control() if c["id_caso"] == "CAS-2002")["contenido"]
    assert (caso["estatus"], caso["tipo"], caso["agente"], caso["fecha"]) == (
        "cerrado",
        "garantia",
        "A-17",
        "2026-12-02",
    )
    assert "falla de fabricación" in caso["descripcion"] and "Empaque dañado" in caso["descripcion"]


def test_editar_una_actualizacion_no_borra_el_historial(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio, cliente="C-002", accion="actualizar", id_caso="CAS-2002", id_pedido=None)
    assert (
        "falla de fabricación" in borrador["descripcion_previa"]
        and borrador["descripcion"] == "Empaque dañado al recibir"
    )
    ruta = f"/api/borradores/{borrador['id_operacion']}"
    with cliente_http("A-17") as http:
        editado = http.patch(
            f"{ruta}?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"], "cambios": {"descripcion": "Envió fotos"}},
        ).json()
        http.post(
            f"{ruta}/confirmaciones?conversacion={borrador['id_conversacion']}", json={"huella": editado["huella"]}
        )
    descripcion = next(c for c in control() if c["id_caso"] == "CAS-2002")["contenido"]["descripcion"]
    assert "falla de fabricación" in descripcion and descripcion.endswith("Actualización: Envió fotos")


@pytest.mark.parametrize("accion", ["crear", "actualizar"])
def test_un_caso_guardado_y_modificado_despues_no_se_da_por_perdido(servicio: Any, accion: str) -> None:
    borrador = propuesta(servicio, accion=accion, id_caso="CAS-2001" if accion == "actualizar" else None)
    assert (
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], True)["estado"]
        == "incierto"
    )
    caso = (
        por_operacion(borrador["id_operacion"])[0]
        if accion == "crear"
        else next(c for c in control() if c["id_caso"] == "CAS-2001")
    )
    cambio = {
        **caso["contenido"],
        "descripcion": caso["contenido"]["descripcion"] + "\nActualización: Lo revisó almacén.",
    }
    version = "1" if accion == "crear" else "2"
    respuesta = httpx.patch(
        f"http://127.0.0.1:{PORT}/casos/numero/{caso['id_caso']}",
        headers={"X-Clave": "clave-pruebas", "If-Match": f'"{version}"'},
        json={"id_cliente": "ACC-501", "huella": "e" * 64, "contenido": cambio},
    )
    assert respuesta.status_code == 200
    final = servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])
    assert (final["estado"], final["id_caso"], final["detalle"]) == ("creado", caso["id_caso"], "cambio_posterior")


def test_un_texto_parecido_de_otra_persona_no_confirma_la_actualizacion(servicio: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    enviado = f"{borrador['descripcion_previa']}\nActualización: {borrador['descripcion']}"
    ajeno = {
        "id_cliente": "ACC-501",
        "huella": "e" * 64,
        "contenido": {"tipo": "producto", "descripcion": enviado + " de otro pedido", "estatus": "abierto"},
    }
    assert (
        httpx.patch(
            f"http://127.0.0.1:{PORT}/casos/numero/CAS-2001",
            headers={"X-Clave": "clave-pruebas", "If-Match": '"1"'},
            json=ajeno,
        ).status_code
        == 200
    )
    final = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert (final["estado"], final["detalle"]) == ("fallido", "cambio_ajeno")


def test_editar_el_borrador_vuelve_a_buscar_casos_parecidos(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio)
    with cliente_http("A-17") as http:
        editado = http.patch(
            f"/api/borradores/{borrador['id_operacion']}?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"], "cambios": {"tipo": "entrega", "id_pedido": None}},
        ).json()
    assert editado["parecidos_disponibles"] and editado["parecidos"] == []


def test_al_actualizar_un_caso_no_se_muestra_como_parecido_a_si_mismo(servicio: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    assert borrador["parecidos_disponibles"] and "CAS-2001" not in {c["id_caso"] for c in borrador["parecidos"]}


def test_dos_pestanas_no_se_pisan_la_edicion(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio)
    ruta = f"/api/borradores/{borrador['id_operacion']}?conversacion={borrador['id_conversacion']}"
    with cliente_http("A-17") as http:
        primera = http.patch(
            ruta,
            json={"huella": borrador["huella"], "cambios": {"descripcion": "Adjuntó la foto", "id_pedido": "p1001"}},
        )
        segunda = http.patch(ruta, json={"huella": borrador["huella"], "cambios": {"tipo": "garantia"}})
        actual = http.get(ruta).json()
    assert primera.status_code == 200 and primera.json()["id_pedido"] == "P-1001"
    assert segunda.status_code == 409 and actual["descripcion"] == "Adjuntó la foto"
    assert "CAS-2001" in {c["id_caso"] for c in actual["parecidos"]}


@pytest.mark.parametrize("otro", [{"tipo": "garantia"}, {"id_pedido": "P-1002"}])
def test_misma_descripcion_con_otro_tipo_o_pedido_no_confirma(servicio: Any, otro: dict[str, str]) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], True)
    caso = next(c for c in control() if c["id_caso"] == "CAS-2001")
    assert (
        httpx.patch(
            f"http://127.0.0.1:{PORT}/casos/numero/CAS-2001",
            headers={"X-Clave": "clave-pruebas", "If-Match": '"2"'},
            json={"id_cliente": "ACC-501", "huella": "e" * 64, "contenido": {**caso["contenido"], **otro}},
        ).status_code
        == 200
    )
    final = servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])
    assert (final["estado"], final["detalle"]) == ("fallido", "cambio_ajeno")


def _crm_que_responde(
    monkeypatch: Any, servicio: Any, codigo: int, cuerpo: bytes = b"{}", cabeceras: dict[str, str] | None = None
) -> None:
    transporte = httpx.MockTransport(lambda _: httpx.Response(codigo, content=cuerpo, headers=cabeceras))
    monkeypatch.setattr(servicio, "_crm", lambda: httpx.Client(base_url="http://crm", transport=transporte))


@pytest.mark.parametrize(
    ("codigo", "cuerpo", "estado"),
    [(429, b"{}", "propuesto"), (408, b"{}", "incierto"), (201, b"<html>", "incierto"), (400, b"{}", "fallido")],
)
def test_cada_respuesta_del_crm_deja_el_borrador_en_un_estado_con_salida(
    servicio: Any, monkeypatch: Any, codigo: int, cuerpo: bytes, estado: str
) -> None:
    borrador = propuesta(servicio)
    with monkeypatch.context() as cambio:
        _crm_que_responde(cambio, servicio, codigo, cuerpo, {"Retry-After": "7"})
        primero = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert primero["estado"] == estado
    if codigo == 429:
        assert primero["detalle"] == "espera:7"
        assert (
            servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)["estado"]
            == "creado"
        )


@pytest.mark.parametrize(("cambia", "esperado"), [(True, "devolucion"), (False, "producto")])
def test_al_actualizar_solo_cambia_el_tipo_si_se_pidio(servicio: Any, cambia: bool, esperado: str) -> None:
    from api.nucleo.db import sesion_app

    previo = propuesta(servicio)
    with sesion_app("A-17", "C-001") as con:
        hilo = {"id_conversacion": previo["id_conversacion"], "id_actor": "A-17", "id_cliente": "C-001"}
        nuevo = servicio.proponer(
            con, hilo, uuid4(), "actualizar", "devolucion", "Envió fotos", None, "CAS-2001", cambia_tipo=cambia
        )
    assert nuevo["tipo"] == esperado


def test_un_envio_abandonado_se_puede_reintentar_sin_duplicar(servicio: Any, monkeypatch: Any) -> None:
    from api.nucleo.db import sesion_app

    monkeypatch.setattr(servicio, "TIEMPO_ESPERA", (0.0,))
    borrador = propuesta(servicio)
    with sesion_app("A-17", "C-001") as con:
        con.execute(
            "UPDATE borrador_caso SET estado='ejecutando', actualizado_en=now() WHERE id_operacion=%s",
            (borrador["id_operacion"],),
        )
    assert servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])["estado"] == "ejecutando"
    with sesion_app("A-17", "C-001") as con:
        con.execute(
            "UPDATE borrador_caso SET actualizado_en=now() - interval '2 minutes' WHERE id_operacion=%s",
            (borrador["id_operacion"],),
        )
    assert servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])["estado"] == "incierto"
    assert (
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)["estado"] == "creado"
    )
    assert len(por_operacion(borrador["id_operacion"])) == 1


def test_una_respuesta_tardia_no_pisa_lo_ya_conciliado(servicio: Any, monkeypatch: Any) -> None:
    borrador = propuesta(servicio)
    original = servicio._crm

    class Corte:
        def __enter__(self) -> Any:
            self.cliente = original().__enter__()
            return self

        def __exit__(self, *_: Any) -> None:
            self.cliente.close()

        def put(self, ruta: str, **datos: Any) -> Any:
            self.cliente.put(ruta, **datos)
            monkeypatch.setattr(servicio, "_crm", original)
            assert servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])["estado"] == "creado"
            raise httpx.ReadError("se perdió la respuesta")

    monkeypatch.setattr(servicio, "_crm", Corte)
    assert (
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)["estado"] == "creado"
    )


def test_un_caso_no_acepta_el_pedido_de_otro_cliente(servicio: Any) -> None:
    from api.nucleo.errores import ErrorNova

    with pytest.raises(ErrorNova) as error:
        propuesta(servicio, id_pedido="P-1004")
    assert error.value.tipo == "pedido_no_encontrado"


def test_el_caso_nuevo_guarda_quien_y_cuando(servicio: Any) -> None:
    borrador = propuesta(servicio)
    servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    contenido = por_operacion(borrador["id_operacion"])[0]["contenido"]
    assert contenido["agente"] == "A-17" and len(contenido["fecha"]) == 10


def test_el_control_del_crm_solo_muestra_la_region_del_agente(servicio: Any, cliente_http: Any) -> None:
    casos = {
        actor: {c["id_cliente"] for c in cliente_http(actor).get("/api/crm/control").json()}
        for actor in ("A-17", "A-28")
    }
    assert casos == {"A-17": {"ACC-501", "ACC-502"}, "A-28": {"ACC-503"}}


def test_ruta_http_devuelve_202_si_resulta_incierto(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio)
    with cliente_http("A-17") as cliente:
        respuesta = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"], "simular_corte": True},
        )
    assert respuesta.status_code == 202
    assert respuesta.json()["estado"] == "incierto"


def test_corte_tras_guardar_queda_incierto_y_conciliacion_unica(servicio: Any) -> None:
    borrador = propuesta(servicio)
    resultado = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], True)
    assert resultado["estado"] == "incierto"
    assert len(por_operacion(borrador["id_operacion"])) == 1
    assert len(control()) == 4
    conciliado = servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])
    assert conciliado["estado"] == "creado"
    assert conciliado["id_caso"] == "CAS-2004"
    assert len(por_operacion(borrador["id_operacion"])) == 1
    assert len(control()) == 4


def test_doble_clic_simultaneo_y_confirmar_dos_veces(servicio: Any) -> None:
    borrador = propuesta(servicio)
    barrera = threading.Barrier(2)
    resultados: list[dict[str, Any]] = []
    errores: list[BaseException] = []

    def ejecutar() -> None:
        try:
            barrera.wait()
            resultados.append(
                servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
            )
        except BaseException as exc:
            errores.append(exc)

    hilos = [threading.Thread(target=ejecutar) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=15)
    assert not errores
    assert len(resultados) == 2
    assert len(por_operacion(borrador["id_operacion"])) == 1
    assert len(control()) == 4
    assert (
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)["estado"] == "creado"
    )
    assert len(control()) == 4


def test_huella_cambiada_rechazada(servicio: Any) -> None:
    borrador = propuesta(servicio)
    with pytest.raises(servicio.ErrorNova) as exc:
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], "0" * 64, False)
    assert exc.value.tipo == "borrador_cambiado"
    assert len(control()) == 3


def test_borrador_vencido(servicio: Any) -> None:
    from api.nucleo.db import sesion_app

    borrador = propuesta(servicio)
    with sesion_app("A-17", "C-001") as con:
        con.execute(
            "UPDATE borrador_caso SET vence_en='2000-01-01T00:00:00+00:00' WHERE id_operacion=%s",
            (borrador["id_operacion"],),
        )
    with pytest.raises(servicio.ErrorNova) as exc:
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert exc.value.tipo == "vencido"
    with sesion_app("A-17", "C-001") as con:
        estado = con.execute(
            "SELECT estado FROM borrador_caso WHERE id_operacion=%s", (borrador["id_operacion"],)
        ).fetchone()["estado"]
    assert estado == "vencido"


def test_caso_creado_vencido_no_pierde_su_estado(servicio: Any) -> None:
    from api.nucleo.db import sesion_app

    borrador = propuesta(servicio)
    creado = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    with sesion_app("A-17", "C-001") as con:
        con.execute(
            "UPDATE borrador_caso SET vence_en='2000-01-01T00:00:00+00:00' WHERE id_operacion=%s",
            (borrador["id_operacion"],),
        )
    repetido = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert repetido["estado"] == creado["estado"] == "creado"


def test_casos_iniciales_y_reinicio_restauran_datos() -> None:
    iniciales = {caso["id_caso"]: caso for caso in control()}
    assert set(iniciales) == {"CAS-2001", "CAS-2002", "CAS-2003"}
    assert iniciales["CAS-2001"]["contenido"]["descripcion"] == "Consulta por una caja con el empaque dañado"
    assert iniciales["CAS-2001"]["contenido"]["agente"] == "A-17"
    assert iniciales["CAS-2001"]["contenido"]["fecha"]
    assert iniciales["CAS-2002"]["contenido"]["estatus"] == "cerrado"
    assert iniciales["CAS-2002"]["contenido"]["descripcion"]
    assert iniciales["CAS-2002"]["contenido"]["agente"]
    assert iniciales["CAS-2002"]["contenido"]["fecha"]
    assert iniciales["CAS-2003"]["contenido"]["tipo"] == "entrega"
    assert iniciales["CAS-2003"]["contenido"]["descripcion"]
    assert iniciales["CAS-2003"]["contenido"]["agente"]
    assert iniciales["CAS-2003"]["contenido"]["fecha"]
    httpx.post(f"http://127.0.0.1:{PORT}/control/reiniciar", headers={"X-Clave": "clave-pruebas"})
    assert {caso["id_caso"] for caso in control()} == {"CAS-2001", "CAS-2002", "CAS-2003"}


def test_reintento_misma_clave_recibe_412_y_recupera_caso(servicio: Any) -> None:
    borrador = propuesta(servicio)
    primero = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], True)
    assert primero["estado"] == "incierto"
    segundo = servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], False)
    assert segundo["estado"] == "creado"
    assert segundo["id_caso"] == "CAS-2004"
    assert len(por_operacion(borrador["id_operacion"])) == 1
    assert len(control()) == 4


def test_actualizacion_con_etag_viejo_y_limite_429() -> None:
    base = f"http://127.0.0.1:{PORT}"
    headers = {"X-Clave": "clave-pruebas", "If-None-Match": "*"}
    body = {"id_cliente": "ACC-501", "huella": "a" * 64, "contenido": {"estatus": "abierto"}}
    creado = httpx.put(f"{base}/casos/op-original", headers=headers, json=body)
    assert creado.status_code == 201
    caso = creado.json()["id_caso"]
    patch = {"id_cliente": "ACC-501", "huella": "b" * 64, "contenido": {"estatus": "cerrado"}}
    actualizado = httpx.patch(
        f"{base}/casos/numero/{caso}", headers={"X-Clave": "clave-pruebas", "If-Match": '"1"'}, json=patch
    )
    assert actualizado.status_code == 200 and actualizado.headers["etag"] == '"2"', (caso, actualizado.text)
    obsoleto = httpx.patch(
        f"{base}/casos/numero/{caso}", headers={"X-Clave": "clave-pruebas", "If-Match": '"1"'}, json=body
    )
    assert obsoleto.status_code == 412
    assert obsoleto.json()["detail"]["error"]["version_actual"]["contenido"] == {"estatus": "cerrado"}
    limitado = httpx.put(f"{base}/casos/op-limite", headers={**headers, "X-Simular": "limite"}, json=body)
    assert limitado.status_code == 429 and limitado.headers["retry-after"] == "2"


def test_actualizacion_completa_http_normal(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    with cliente_http("A-17") as cliente:
        respuesta = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"]},
        )
    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "creado"
    assert respuesta.json()["detalle"] == "actualizado"
    assert respuesta.json()["id_caso"] == "CAS-2001"


def test_actualizacion_http_con_etag_viejo_muestra_version_actual(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    body = {
        "id_cliente": "ACC-501",
        "huella": "f" * 64,
        "contenido": {"tipo": "producto", "descripcion": "Cambio externo", "estatus": "abierto"},
    }
    cambio = httpx.patch(
        f"http://127.0.0.1:{PORT}/casos/numero/CAS-2001",
        headers={"X-Clave": "clave-pruebas", "If-Match": '"1"'},
        json=body,
    )
    assert cambio.status_code == 200
    with cliente_http("A-17") as cliente:
        respuesta = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"]},
        )
    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "fallido"
    assert respuesta.json()["detalle"] == "cambio_ajeno"
    assert respuesta.json()["version_actual"]["descripcion"] == "Cambio externo"


def test_actualizacion_http_corte_se_concilia_por_numero(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    with cliente_http("A-17") as cliente:
        confirmacion = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"], "simular_corte": True},
        )
        assert confirmacion.status_code == 202
        assert confirmacion.json()["estado"] == "incierto"
        conciliacion = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/conciliar?conversacion={borrador['id_conversacion']}"
        )
    assert conciliacion.status_code == 200
    assert conciliacion.json()["estado"] == "creado"
    assert conciliacion.json()["detalle"] == "actualizado"


def test_actualizacion_http_reintento_412_reconoce_el_cambio_aplicado(servicio: Any, cliente_http: Any) -> None:
    borrador = propuesta(servicio, accion="actualizar", id_caso="CAS-2001")
    with cliente_http("A-17") as cliente:
        confirmacion = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"], "simular_corte": True},
        )
        assert confirmacion.status_code == 202
        assert confirmacion.json()["estado"] == "incierto"
        reintento = cliente.post(
            f"/api/borradores/{borrador['id_operacion']}/confirmaciones?conversacion={borrador['id_conversacion']}",
            json={"huella": borrador["huella"]},
        )
    assert reintento.status_code == 200
    assert reintento.json()["estado"] == "creado"
    assert reintento.json()["detalle"] == "actualizado"


def test_parecidos_informa_indisponibilidad_del_crm(servicio: Any, monkeypatch: Any) -> None:
    class CRMNoDisponible:
        def __enter__(self) -> CRMNoDisponible:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def get(self, *args: Any, **kwargs: Any) -> Any:
            raise httpx.ConnectError("sin CRM")

    monkeypatch.setattr(servicio, "_crm", CRMNoDisponible)
    borrador = propuesta(servicio)
    assert borrador["parecidos"] == []
    assert borrador["parecidos_disponibles"] is False


@pytest.mark.parametrize("codigo", [429, 500])
def test_un_crm_caido_no_se_presenta_como_caso_inexistente(servicio: Any, monkeypatch: Any, codigo: int) -> None:
    from api.nucleo.db import sesion_app
    from api.nucleo.errores import ErrorNova

    hilo = {"id_conversacion": propuesta(servicio)["id_conversacion"], "id_actor": "A-17", "id_cliente": "C-001"}
    _crm_que_responde(monkeypatch, servicio, codigo)
    with pytest.raises(ErrorNova) as error, sesion_app("A-17", "C-001") as con:
        servicio.proponer(con, hilo, uuid4(), "actualizar", "producto", "Envió fotos", None, "CAS-2001")
    assert error.value.tipo == "crm_no_disponible"


def test_sin_equivalencia(servicio: Any) -> None:
    from api.nucleo.db import sesion_app, sesion_ingesta

    with sesion_ingesta() as con:
        con.execute("UPDATE cliente_equivalencia SET estado='pendiente' WHERE id_cliente='C-001'")
    try:
        with sesion_app("A-17", "C-001") as con:
            conversacion = con.execute(
                "INSERT INTO conversacion(id_actor,id_cliente) VALUES (%s,%s) RETURNING id_conversacion",
                ("A-17", "C-001"),
            ).fetchone()
            with pytest.raises(servicio.ErrorNova) as exc:
                servicio.proponer(
                    con,
                    {"id_conversacion": conversacion["id_conversacion"], "id_actor": "A-17", "id_cliente": "C-001"},
                    uuid4(),
                    "crear",
                    "producto",
                    "Falla",
                    None,
                    None,
                )
        assert exc.value.tipo == "sin_equivalencia"
    finally:
        with sesion_ingesta() as con:
            con.execute("UPDATE cliente_equivalencia SET estado='verificada' WHERE id_cliente='C-001'")


def test_reinicio_del_proceso_entre_envio_y_conciliacion(servicio: Any, servidor: subprocess.Popen[bytes]) -> None:
    borrador = propuesta(servicio)
    assert (
        servicio.confirmar(perfil(), "C-001", borrador["id_operacion"], borrador["huella"], True)["estado"]
        == "incierto"
    )
    servidor.terminate()
    servidor.wait(timeout=5)
    nuevo = iniciar_simulador()
    try:
        assert len(por_operacion(borrador["id_operacion"])) == 1
        assert len(control()) == 4
        assert servicio.conciliar(perfil(), "C-001", borrador["id_operacion"])["estado"] == "creado"
    finally:
        nuevo.terminate()
        nuevo.wait(timeout=5)
