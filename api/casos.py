from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
from psycopg.types.json import Jsonb

from api.nucleo.auditoria import registrar
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import sesion_app
from api.nucleo.errores import ErrorNova, NoEncontrado
from api.nucleo.identidad import Perfil

TIEMPO_ESPERA = (0.0, 1.0, 3.0)
MAXIMO_DESCRIPCION = 2000
_NUMERO_DE_CASO = re.compile(r"CAS-\d+")
_AGREGADO = "\nActualización: "
_ENVIO_ABANDONADO = timedelta(seconds=60)  # más que la espera máxima del CRM


def _error(codigo: int, tipo: str, mensaje: str, **extra: Any) -> ErrorNova:
    return ErrorNova(codigo, tipo, mensaje, **extra)


def _json_param(valor: Any) -> Jsonb:
    return Jsonb(valor)


def _canonico(contenido: dict[str, Any]) -> tuple[str, str]:
    texto = json.dumps(contenido, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return texto, hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _fila(con: Any, id_operacion: str, bloquear: bool = False) -> dict[str, Any]:
    fila = con.execute(
        f"SELECT * FROM borrador_caso WHERE id_operacion = %s{' FOR UPDATE' if bloquear else ''}", (UUID(id_operacion),)
    ).fetchone()
    if fila is None:
        raise NoEncontrado()
    return fila


def _auditar_denegacion(perfil: Perfil) -> None:
    with sesion_app(perfil.id_actor) as con:
        registrar(
            con,
            uuid4(),
            perfil.id_actor,
            "acceso_denegado_o_inexistente",
            id_cliente=None,
            solicitado_por="persona",
            ejecutado_por="sistema",
        )


def _perfil_autorizado(perfil: Perfil, fila: dict[str, Any]) -> None:
    if perfil.id_actor != fila["id_actor"] or (perfil.rol == "cliente" and perfil.id_cliente != fila["id_cliente"]):
        raise NoEncontrado()


def _auditar(
    con: Any, fila: dict[str, Any], evento: str, solicitado: str, ejecutado: str, detalle: dict[str, Any] | None = None
) -> None:
    registrar(
        con,
        fila["traza"],
        fila["id_actor"],
        evento,
        id_cliente=fila["id_cliente"],
        solicitado_por=solicitado,
        ejecutado_por=ejecutado,
        **(detalle or {}),
    )


def _crm() -> httpx.Client:
    configuracion = obtener_configuracion()
    return httpx.Client(
        base_url=configuracion.crm_url.rstrip("/"), headers={"X-Clave": configuracion.crm_clave}, timeout=10.0
    )


def _contenido(fila: dict[str, Any]) -> dict[str, Any]:
    return fila["contenido"]


def _respuesta(
    fila: dict[str, Any],
    parecidos: list[dict[str, Any]] | None = None,
    parecidos_disponibles: bool | None = None,
    version_actual: dict[str, Any] | None = None,
) -> dict[str, Any]:
    contenido = _contenido(fila)
    previa = fila["descripcion_previa"]
    if previa is not None:  # el historial va aparte: la persona solo edita lo que se agrega
        contenido = {
            **contenido,
            "descripcion": contenido["descripcion"].removeprefix(previa + _AGREGADO),
            "descripcion_previa": previa,
        }
    vencido = fila["estado"] == "propuesto" and _vencido(fila["vence_en"])
    salida = {
        **contenido,
        "id_operacion": str(fila["id_operacion"]),
        "id_conversacion": str(fila["id_conversacion"]),
        "accion": fila["accion"],
        "vence_en": fila["vence_en"],
        "estado": "vencido" if vencido else fila["estado"],
        "huella": fila["huella"],
        "intentos": fila["intentos"],
        "detalle": fila["detalle"],
    }
    if fila["id_caso"]:
        salida["id_caso"] = fila["id_caso"]
    if parecidos is not None:
        salida["parecidos"] = parecidos
    if parecidos_disponibles is not None:
        salida["parecidos_disponibles"] = parecidos_disponibles
    if version_actual is not None:
        salida["version_actual"] = version_actual
    return salida


def _pedido_del_cliente(con: Any, id_pedido: str | None) -> None:
    if id_pedido and con.execute("SELECT 1 FROM pedido WHERE id_pedido=%s", (id_pedido,)).fetchone() is None:
        raise _error(
            422, "pedido_no_encontrado", "No encontramos ese pedido entre los de este cliente. Revisa el número."
        )


def _cuenta_verificada(con: Any, id_cliente: str) -> str:
    fila = con.execute(
        "SELECT id_cuenta_crm,estado FROM cliente_equivalencia WHERE id_cliente=%s", (id_cliente,)
    ).fetchone()
    if fila is None or fila["estado"] != "verificada":
        raise _error(422, "sin_equivalencia", "El cliente no tiene equivalencia CRM verificada.")
    return fila["id_cuenta_crm"]


def _revalidar_destino(con: Any, fila: dict[str, Any]) -> None:
    """Entre la propuesta y la confirmación pudo cambiar la cuenta o el dueño del pedido."""
    if _cuenta_verificada(con, fila["id_cliente"]) != fila["id_cuenta_crm"]:
        raise _error(409, "destino_cambiado", "La cuenta del cliente cambió en el CRM. Pide un borrador nuevo.")
    _pedido_del_cliente(con, _contenido(fila).get("id_pedido"))


def _buscar_parecidos(
    cuenta: str, id_pedido: str | None, tipo: str, propio: str | None
) -> tuple[list[dict[str, Any]], bool]:
    try:
        with _crm() as cliente_http:
            respuesta = cliente_http.get("/casos", params={"id_cuenta": cuenta})
            respuesta.raise_for_status()
            abiertos = [caso for caso in respuesta.json() if caso["contenido"].get("estatus") == "abierto"]
    except httpx.HTTPError:
        return [], False
    return [
        caso
        for caso in abiertos
        if caso["id_caso"] != propio
        and (
            (id_pedido is not None and caso["contenido"].get("id_pedido") == id_pedido)
            or caso["contenido"].get("tipo") == tipo
        )
    ], True


def proponer(
    con: Any,
    conversacion: dict[str, Any],
    traza: UUID,
    accion: str,
    tipo: str,
    descripcion: str,
    id_pedido: str | None,
    id_caso: str | None,
    cambia_tipo: bool = False,
) -> dict[str, Any]:
    if accion not in {"crear", "actualizar"}:
        raise _error(422, "accion_invalida", "La acción debe ser crear o actualizar.")
    cliente = conversacion["id_cliente"]
    actor = conversacion["id_actor"]
    if con.execute("SELECT rol FROM actor WHERE id_actor=%s", (actor,)).fetchone()["rol"] != "agente":
        raise _error(403, "solo_agentes", "Solo un agente puede registrar casos.")
    if not cliente:
        raise _error(409, "cliente_no_activo", "Selecciona un cliente antes de proponer el caso.")
    cuenta = _cuenta_verificada(con, cliente)
    if accion == "actualizar" and not id_caso:
        raise _error(422, "caso_requerido", "Para actualizar se requiere el número de caso.")
    if accion == "actualizar" and not _NUMERO_DE_CASO.fullmatch(id_caso):  # el número forma parte de la ruta del CRM
        raise _error(422, "caso_invalido", "El número de caso no es válido.")
    _pedido_del_cliente(con, id_pedido)
    if accion == "crear":
        id_caso = None  # Solo el CRM asigna el número al crear el caso.
    contenido = {
        "tipo": tipo,
        "descripcion": descripcion.strip()[:MAXIMO_DESCRIPCION],
        "id_pedido": id_pedido,
        "id_caso": id_caso,
        "estatus": "abierto",
        "agente": actor,
        "fecha": datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat(),
    }
    etag_leido = previa = None
    if accion == "actualizar":
        try:
            with _crm() as cliente_http:
                existente = cliente_http.get(f"/casos/numero/{id_caso}")
            if existente.status_code == 404:
                raise NoEncontrado()
            existente.raise_for_status()
            if existente.json().get("id_cliente") != cuenta:
                raise NoEncontrado()
            etag_leido = existente.headers.get("ETag")
            previo = existente.json()["contenido"]
            previa = previo.get("descripcion") or ""
            contenido = {
                **contenido,
                **previo,
                "tipo": tipo if cambia_tipo else previo.get("tipo", tipo),
                "id_caso": id_caso,
                "id_pedido": id_pedido or previo.get("id_pedido"),
                "descripcion": previa + _AGREGADO + contenido["descripcion"],
            }
        except httpx.HTTPError as exc:
            raise _error(503, "crm_no_disponible", "No pude verificar el caso en el CRM.") from exc
    _, huella = _canonico(contenido)
    fila = con.execute(
        """INSERT INTO borrador_caso
        (id_operacion,id_conversacion,id_actor,id_cliente,traza,accion,contenido,contenido_ia,huella,id_caso,etag_leido,
         id_cuenta_crm,descripcion_previa)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            uuid4(),
            UUID(str(conversacion["id_conversacion"])),
            actor,
            cliente,
            traza,
            accion,
            _json_param(contenido),
            _json_param(contenido),
            huella,
            id_caso,
            etag_leido,
            cuenta,
            previa,
        ),
    ).fetchone()
    _auditar(con, fila, "borrador_propuesto", "ia", "ia", {"accion": accion, "huella": huella})
    return _respuesta(fila, *_buscar_parecidos(cuenta, id_pedido, tipo, id_caso))


def editar(con: Any, id_operacion: str, cambios: dict[str, Any], huella_vista: str) -> dict[str, Any]:
    fila = _fila(con, id_operacion)
    if fila["estado"] != "propuesto":
        raise _error(
            409,
            "estado_no_editable",
            "Este borrador ya no se puede editar: el caso ya se envió.",
            estado=fila["estado"],
        )
    if _vencido(fila["vence_en"]):
        raise _error(409, "borrador_vencido", "El borrador venció. Pide uno nuevo.", estado="vencido")
    if huella_vista != fila["huella"]:  # otra pestaña guardó antes: no se pisa su cambio
        raise _error(409, "borrador_cambiado", "El borrador cambió en otra pestaña y tu cambio no se guardó.")
    permitidos = {"tipo", "descripcion", "id_pedido"}
    if cambios.keys() - permitidos:
        raise _error(422, "campo_invalido", "El borrador contiene campos no editables.")
    _pedido_del_cliente(con, cambios.get("id_pedido"))
    contenido = _contenido(fila)
    anterior = dict(contenido)
    if "descripcion" in cambios and fila["descripcion_previa"] is not None:
        cambios = {**cambios, "descripcion": fila["descripcion_previa"] + _AGREGADO + cambios["descripcion"]}
    contenido.update(cambios)
    _, huella = _canonico(contenido)
    actualizado = con.execute(
        """UPDATE borrador_caso SET contenido=%s,huella=%s,actualizado_en=now()
        WHERE id_operacion=%s AND huella=%s AND estado='propuesto' AND vence_en > now() RETURNING *""",
        (_json_param(contenido), huella, UUID(id_operacion), fila["huella"]),
    ).fetchone()
    if actualizado is None:
        actual = _fila(con, id_operacion)
        raise _error(409, "estado_no_editable", "El borrador cambió durante la edición.", estado=actual["estado"])
    diferencias = {
        campo: {"antes": anterior.get(campo), "despues": contenido.get(campo)}
        for campo in permitidos
        if anterior.get(campo) != contenido.get(campo)
    }
    _auditar(con, actualizado, "borrador_editado", "persona", "persona", {"diferencias": diferencias})
    return _respuesta(
        actualizado,
        *_buscar_parecidos(fila["id_cuenta_crm"], contenido.get("id_pedido"), contenido["tipo"], fila["id_caso"]),
    )


def _guardar_estado(
    con: Any,
    id_operacion: str,
    estado: str,
    id_caso: str | None = None,
    detalle: str | None = None,
    incrementar: bool = False,
) -> dict[str, Any]:
    return con.execute(
        """UPDATE borrador_caso SET estado=%s,id_caso=COALESCE(%s,id_caso),detalle=%s,
        intentos=intentos + %s,actualizado_en=now() WHERE id_operacion=%s RETURNING *""",
        (estado, id_caso, detalle, 1 if incrementar else 0, UUID(id_operacion)),
    ).fetchone()


def _vencido(vence: datetime) -> bool:
    return vence <= datetime.now(timezone.utc)


def _crm_caso(id_operacion: str) -> tuple[dict[str, Any] | None, str | None]:
    with _crm() as cliente_http:
        respuesta = cliente_http.get(f"/casos/{id_operacion}")
    if respuesta.status_code == 404:
        return None, None
    respuesta.raise_for_status()
    return respuesta.json(), respuesta.headers.get("ETag")


def _crm_caso_numero(id_caso: str) -> tuple[dict[str, Any] | None, str | None]:
    with _crm() as cliente_http:
        respuesta = cliente_http.get(f"/casos/numero/{id_caso}")
    if respuesta.status_code == 404:
        return None, None
    respuesta.raise_for_status()
    return respuesta.json(), respuesta.headers.get("ETag")


def _cambio_posterior(externo: dict[str, Any], huella: str) -> str | None:
    """La clave externa es nuestra: el caso se creó, aunque alguien lo haya modificado después."""
    return None if externo["huella"] == huella else "cambio_posterior"


def _conserva_lo_enviado(fila: dict[str, Any], externo: dict[str, Any]) -> bool:
    """Lo nuestro sigue entero y, si hay algo más, es otra actualización. Que un texto contenga a otro no basta."""
    nuestro, ajeno = _contenido(fila), externo.get("contenido") or {}
    if any(nuestro.get(campo) != ajeno.get(campo) for campo in ("tipo", "id_pedido")):
        return False
    enviado, actual = nuestro["descripcion"], str(ajeno.get("descripcion"))
    return actual == enviado or actual.startswith(enviado + _AGREGADO)


def _estado_actualizacion(
    fila: dict[str, Any], externo: dict[str, Any] | None, etag: str | None, id_cuenta_crm: str, pudo_llegar: bool = True
) -> tuple[str, str | None, str | None, dict[str, Any] | None]:
    if externo is None:
        return "incierto", None, None, None
    if externo.get("id_cliente") != id_cuenta_crm:
        return "fallido", None, "otra_cuenta", None  # nunca se muestra un caso de otra cuenta
    if externo.get("huella") == fila["huella"]:
        return "creado", externo.get("id_caso"), "actualizado", None
    if pudo_llegar and fila["estado"] != "propuesto" and _conserva_lo_enviado(fila, externo):
        return "creado", externo.get("id_caso"), "cambio_posterior", None
    if etag == fila["etag_leido"]:
        return "incierto", None, None, None
    return "fallido", None, "cambio_ajeno", externo.get("contenido")


def _cerrar_envio(
    perfil: Perfil,
    id_cliente: str,
    enviado: dict[str, Any],
    estado: str,
    id_caso: str | None,
    detalle: str | None,
    version_actual: dict[str, Any] | None = None,
    **auditoria: Any,
) -> dict[str, Any]:
    """Si mientras tanto una conciliación ya resolvió este envío, su resultado se conserva."""
    with sesion_app(perfil.id_actor, id_cliente) as con:
        fila = con.execute(
            "SELECT * FROM borrador_caso WHERE id_operacion=%s FOR UPDATE", (enviado["id_operacion"],)
        ).fetchone()
        if (fila["estado"], fila["intentos"]) != ("ejecutando", enviado["intentos"]):
            return _respuesta(fila)
        actual = _guardar_estado(con, str(enviado["id_operacion"]), estado, id_caso, detalle)
        _auditar(
            con, actual, "caso_resultado", "sistema", "sistema", {"estado": estado, "id_caso": id_caso, **auditoria}
        )
        return _respuesta(actual, version_actual=version_actual)


def confirmar(perfil: Perfil, id_cliente: str, id_operacion: str, huella: str, simular_corte: bool) -> dict[str, Any]:
    actor = perfil.id_actor
    with sesion_app(actor, id_cliente) as con:
        previa = _fila(con, id_operacion)
        _perfil_autorizado(perfil, previa)
        if previa["id_cliente"] != id_cliente:
            raise NoEncontrado()
        vencido = previa["estado"] == "propuesto" and _vencido(previa["vence_en"])
    if vencido:
        with sesion_app(actor, id_cliente) as con:
            previa = _fila(con, id_operacion)
            if previa["estado"] != "vencido":
                actual = _guardar_estado(con, id_operacion, "vencido", detalle="Borrador vencido")
                _auditar(con, actual, "caso_fallido", "sistema", "sistema", {"causa": "vencido"})
        raise _error(409, "vencido", "El borrador venció.")
    with sesion_app(actor, id_cliente) as con:
        fila = _fila(con, id_operacion)
        _perfil_autorizado(perfil, fila)
        if huella != fila["huella"]:
            raise _error(
                409,
                "borrador_cambiado",
                "El borrador cambió en otra pestaña. Revisa la versión actual y confirma otra vez.",
            )
        if fila["estado"] in {"propuesto", "incierto"}:
            _revalidar_destino(con, fila)
        reintento = fila["estado"] == "incierto"
        permitido = con.execute(
            """UPDATE borrador_caso SET estado='ejecutando',intentos=intentos+1,actualizado_en=now()
             WHERE id_operacion=%s AND huella=%s
             AND (estado='incierto' OR (estado='propuesto' AND vence_en > now())) RETURNING *""",
            (UUID(id_operacion), huella),
        ).fetchone()
        if permitido is None:
            return _respuesta(_fila(con, id_operacion))
        fila = permitido
        _auditar(con, fila, "caso_confirmado", "persona", "persona", {"huella": huella})
        _auditar(con, fila, "envio_crm", "persona", "sistema", {"id_operacion": id_operacion})
        payload = {"id_cliente": fila["id_cuenta_crm"], "huella": fila["huella"], "contenido": _contenido(fila)}
        accion, id_caso, etag = fila["accion"], fila["id_caso"], fila["etag_leido"]

    version_actual = None
    detalle = None
    try:
        with _crm() as cliente_http:
            headers: dict[str, str] = {"X-Simular": "cortar_respuesta"} if simular_corte else {}
            if accion == "crear":
                headers["If-None-Match"] = "*"
                respuesta = cliente_http.put(f"/casos/{id_operacion}", json=payload, headers=headers)
            else:
                if not etag:
                    existente, etag = _crm_caso_numero(id_caso)
                    if existente is None:
                        raise NoEncontrado()
                headers["If-Match"] = etag
                respuesta = cliente_http.patch(f"/casos/numero/{id_caso}", json=payload, headers=headers)
        if respuesta.status_code == 429:
            # No se guardó y se puede repetir. Pero si era un reintento, no dice si el envío anterior llegó.
            espera = respuesta.headers.get("Retry-After") or "30"
            return _cerrar_envio(
                perfil,
                id_cliente,
                fila,
                "incierto" if reintento else "propuesto",
                None,
                f"espera:{espera}",
                http=429,
                retry_after=espera,
            )
        if respuesta.status_code == 412 and accion == "crear":
            existente, _ = _crm_caso(id_operacion)
            if existente and existente["id_cliente"] == payload["id_cliente"]:
                id_caso, estado, detalle = existente["id_caso"], "creado", _cambio_posterior(existente, huella)
            else:
                estado = "fallido"
        elif respuesta.status_code == 412 and accion == "actualizar":
            existente, etag_actual = _crm_caso_numero(id_caso)
            with sesion_app(actor, id_cliente) as con:
                borrador = _fila(con, id_operacion)
            estado, id_caso, detalle, version_actual = _estado_actualizacion(
                borrador, existente, etag_actual, borrador["id_cuenta_crm"], pudo_llegar=reintento
            )
        elif respuesta.is_success:
            id_caso, estado = respuesta.json()["id_caso"], "creado"
            if accion == "actualizar":
                detalle = "actualizado"
        elif respuesta.status_code == 408 or respuesta.status_code >= 500:
            estado = "incierto"
        else:
            estado = "fallido"
    except NoEncontrado:
        estado, id_caso, detalle = "fallido", None, "no_encontrado"
    except (httpx.HTTPError, ValueError, KeyError) as exc:  # sin una respuesta legible no se sabe si se guardó
        estado, id_caso, detalle = "incierto", None, type(exc).__name__
    return _cerrar_envio(perfil, id_cliente, fila, estado, id_caso, detalle, version_actual)


def conciliar(perfil: Perfil, id_cliente: str, id_operacion: str) -> dict[str, Any]:
    actor = perfil.id_actor
    with sesion_app(actor, id_cliente) as con:
        fila = _fila(con, id_operacion)
        _perfil_autorizado(perfil, fila)
        if fila["id_cliente"] != id_cliente:
            raise NoEncontrado()
        if fila["estado"] not in {"incierto", "ejecutando"}:
            return _respuesta(fila)
    for pausa in TIEMPO_ESPERA:
        if pausa:
            time.sleep(pausa)
        try:
            if fila["accion"] == "actualizar":
                externo, etag = _crm_caso_numero(fila["id_caso"])
            else:
                externo, etag = _crm_caso(id_operacion)
        except httpx.HTTPError:
            continue
        if externo is None:
            continue
        with sesion_app(actor, id_cliente) as con:
            fila = _fila(con, id_operacion, bloquear=True)
            if fila["estado"] not in {"incierto", "ejecutando"}:  # otra petición ya lo resolvió
                return _respuesta(fila)
            if fila["accion"] == "actualizar":
                estado, id_caso, detalle, version_actual = _estado_actualizacion(
                    fila, externo, etag, fila["id_cuenta_crm"]
                )
                if estado == "incierto":
                    continue
                actualizado = _guardar_estado(con, id_operacion, estado, id_caso, detalle)
                evento = "caso_conciliado" if estado == "creado" else "caso_resultado"
                _auditar(
                    con,
                    actualizado,
                    evento,
                    "sistema",
                    "sistema",
                    {"estado": estado, "id_caso": id_caso, "detalle": detalle},
                )
                return _respuesta(actualizado, version_actual=version_actual)
            if externo["id_cliente"] != fila["id_cuenta_crm"]:
                actualizado = _guardar_estado(con, id_operacion, "fallido", detalle="otra_cuenta")
                _auditar(
                    con,
                    actualizado,
                    "caso_resultado",
                    "sistema",
                    "sistema",
                    {"estado": "fallido", "causa": "otra_cuenta"},
                )
                return _respuesta(actualizado)
            actualizado = _guardar_estado(
                con, id_operacion, "creado", externo["id_caso"], _cambio_posterior(externo, fila["huella"])
            )
            _auditar(con, actualizado, "caso_conciliado", "sistema", "sistema", {"id_caso": externo["id_caso"]})
            return _respuesta(actualizado)
    with sesion_app(actor, id_cliente) as con:
        fila = _fila(con, id_operacion, bloquear=True)
        if fila["estado"] == "ejecutando" and datetime.now(timezone.utc) - fila["actualizado_en"] > _ENVIO_ABANDONADO:
            # La API se detuvo a mitad del envío. Reintentar es seguro: la clave es la misma y no duplica.
            fila = _guardar_estado(con, id_operacion, "incierto", detalle="envio_interrumpido")
        _auditar(con, fila, "caso_conciliado", "persona", "sistema", {"resultado": "sigue_incierto"})
        return _respuesta(fila)
