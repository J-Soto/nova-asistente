import hmac
import os
from collections import defaultdict, deque
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Request
from pydantic import BaseModel

from api.nucleo.config import obtener_configuracion
from api.nucleo.errores import ErrorNova
from api.nucleo.identidad import emitir_token, perfiles

rutas = APIRouter()
_fallos: dict[str, deque[float]] = defaultdict(deque)
_cerrojo_fallos = Lock()
_VENTANA_SEGUNDOS = 60.0
_MAX_FALLOS = 5


class SolicitudSesion(BaseModel):
    id_actor: str
    codigo: str = ""


@rutas.get("/perfiles")
def listar_perfiles() -> list[dict[str, object]]:
    return [p.__dict__ for p in perfiles()]


def _direccion(request: Request) -> str:
    """En Render, X-Forwarded-For lo puede escribir el visitante. CF-Connecting-IP lo pone Cloudflare y rechaza a quien lo envía."""
    if os.environ.get("RENDER"):
        return request.headers.get("cf-connecting-ip", "sin-direccion")
    return request.client.host if request.client else "desconocida"


def _codigo_valido(codigo: str, esperado: str) -> bool:
    return hmac.compare_digest(codigo.encode("utf-8"), esperado.encode("utf-8"))


def _bloqueada(direccion: str, ahora: float) -> bool:
    for clave in list(_fallos):
        while _fallos[clave] and ahora - _fallos[clave][0] >= _VENTANA_SEGUNDOS:
            _fallos[clave].popleft()
        if not _fallos[clave]:
            del _fallos[clave]
    return len(_fallos.get(direccion, ())) >= _MAX_FALLOS


@rutas.post("/sesion")
def iniciar_sesion(solicitud: SolicitudSesion, request: Request) -> dict[str, object]:
    configuracion = obtener_configuracion()
    if configuracion.codigo_acceso:
        direccion, ahora = _direccion(request), monotonic()
        # El bloqueo va antes de mirar el código: si no, se podría seguir probando hasta acertar.
        # Todo ocurre en un solo candado para que varios intentos a la vez también cuenten.
        with _cerrojo_fallos:
            if _bloqueada(direccion, ahora):
                raise ErrorNova(429, "limite_sesion", "Demasiados intentos. Intenta de nuevo en un minuto.")
            valido = _codigo_valido(solicitud.codigo, configuracion.codigo_acceso)
            if not valido:
                _fallos[direccion].append(ahora)
        if not valido:
            raise ErrorNova(401, "codigo_incorrecto", "El código de acceso no es correcto.")
    perfil = next((p for p in perfiles() if p.id_actor == solicitud.id_actor), None)
    if perfil is None:
        raise ErrorNova(401, "sesion_invalida", "No se pudo iniciar la sesión.")
    return {"token": emitir_token(solicitud.id_actor), "perfil": perfil.__dict__}
