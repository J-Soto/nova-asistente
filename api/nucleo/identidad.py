import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from fastapi import Header

from api.nucleo.config import obtener_configuracion
from api.nucleo.db import conexion_admin
from api.nucleo.errores import ErrorNova


@dataclass(frozen=True)
class Perfil:
    id_actor: str
    nombre: str
    rol: str
    id_cliente: str | None
    regiones: list[str]


def perfiles() -> list[Perfil]:
    with conexion_admin().connection() as con:
        filas = con.execute(
            "SELECT a.id_actor, a.nombre, a.rol, a.id_cliente, COALESCE(array_agg(r.region) FILTER (WHERE r.vigente), '{}') AS regiones FROM actor a LEFT JOIN actor_region r USING (id_actor) WHERE a.activo GROUP BY a.id_actor ORDER BY a.id_actor"
        ).fetchall()
    return [Perfil(**fila) for fila in filas]


def emitir_token(id_actor: str) -> str:
    perfil = next((p for p in perfiles() if p.id_actor == id_actor), None)
    if perfil is None:
        raise ErrorNova(401, "sesion_invalida", "No se pudo iniciar la sesión.")
    contenido = {"sub": id_actor, "exp": int(time.time()) + 43200}
    carga = base64.urlsafe_b64encode(json.dumps(contenido, separators=(",", ":")).encode()).decode().rstrip("=")
    firma = hmac.new(obtener_configuracion().clave_sesion.encode(), carga.encode(), hashlib.sha256).digest()
    return f"{carga}.{base64.urlsafe_b64encode(firma).decode().rstrip('=')}"


def _decodificar(token: str) -> str:
    try:
        carga, firma = token.split(".", 1)
        esperada = hmac.new(obtener_configuracion().clave_sesion.encode(), carga.encode(), hashlib.sha256).digest()
        recibida = base64.urlsafe_b64decode(firma + "=" * (-len(firma) % 4))
        if not hmac.compare_digest(esperada, recibida):
            raise ValueError
        datos = json.loads(base64.urlsafe_b64decode(carga + "=" * (-len(carga) % 4)))
        if int(datos["exp"]) < time.time():
            raise ValueError
        return str(datos["sub"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise ErrorNova(401, "sesion_invalida", "La sesión no es válida.") from None


def perfil_actual(authorization: str | None = Header(default=None)) -> Perfil:
    if not authorization or not authorization.startswith("Bearer "):
        raise ErrorNova(401, "sesion_invalida", "La sesión no es válida.")
    id_actor = _decodificar(authorization[7:])
    perfil = next((p for p in perfiles() if p.id_actor == id_actor), None)
    if perfil is None:
        raise ErrorNova(401, "sesion_invalida", "La sesión no es válida.")
    return perfil
