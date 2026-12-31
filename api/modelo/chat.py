from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from openai import APIConnectionError, InternalServerError, OpenAI, RateLimitError

from api.modelo.proveedores import EXTERNOS
from api.nucleo.config import obtener_configuracion

ESQUEMA_RESPUESTA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "afirmaciones": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "texto": {"type": "string"},
                    "citas": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["texto", "citas"],
            },
        },
        "aclaracion": {"type": ["string", "null"]},
        "tipo": {
            "type": "string",
            "enum": ["respuesta", "aclaracion", "sin_evidencia", "derivacion", "bloqueo"],
        },
    },
    "required": ["afirmaciones", "aclaracion", "tipo"],
}


def _cliente() -> OpenAI:
    cfg = obtener_configuracion()
    return OpenAI(
        api_key=cfg.modelo_clave or ("local" if cfg.modelo_proveedor == "local" else None),
        base_url=cfg.modelo_url or None,
        timeout=cfg.modelo_timeout_llamada,
        max_retries=0,  # los reintentos se hacen en conversar, dentro del tiempo del turno
    )


@dataclass(frozen=True)
class Llamada:
    id: str
    nombre: str
    argumentos: dict[str, Any]


@dataclass(frozen=True)
class Paso:
    llamadas: list[Llamada]
    texto: str
    entrada: int
    salida: int


class _Responses:
    def __init__(self, cliente: OpenAI, mensajes: list[dict[str, Any]], herramientas: list[dict[str, Any]]) -> None:
        self.cliente, self.entrada, self.herramientas = cliente, list(mensajes), herramientas

    def pedir(self, eleccion: str, espera: float) -> Paso:
        cfg = obtener_configuracion()
        respuesta = self.cliente.with_options(timeout=espera).responses.create(
            model=cfg.modelo_nombre,
            input=self.entrada,
            tools=self.herramientas,
            tool_choice=eleccion,
            store=False,
            **({"temperature": 0} if cfg.modelo_proveedor == "local" else {}),
            text={
                "format": {"type": "json_schema", "name": "respuesta_nova", "strict": True, "schema": ESQUEMA_RESPUESTA}
            },
        )
        llamadas = [item for item in respuesta.output if getattr(item, "type", None) == "function_call"]
        if llamadas:
            self.entrada.extend(respuesta.output)
        uso = getattr(respuesta, "usage", None)
        return Paso(
            [Llamada(item.call_id, item.name, json.loads(item.arguments)) for item in llamadas],
            "" if llamadas else respuesta.output_text,
            int(getattr(uso, "input_tokens", 0) or 0),
            int(getattr(uso, "output_tokens", 0) or 0),
        )

    def agregar_resultado(self, llamada: Llamada, resultado: str) -> None:
        self.entrada.append({"type": "function_call_output", "call_id": llamada.id, "output": resultado})


class _Chat:
    def __init__(self, cliente: OpenAI, mensajes: list[dict[str, Any]], herramientas: list[dict[str, Any]]) -> None:
        self.cliente, self.mensajes = cliente, list(mensajes)
        self.herramientas = [
            {"type": "function", "function": {clave: h[clave] for clave in ("name", "description", "parameters")}}
            for h in herramientas
        ]

    def pedir(self, eleccion: str, espera: float) -> Paso:
        cfg = obtener_configuracion()
        proveedor = EXTERNOS[cfg.modelo_proveedor]
        inicio = time.monotonic()
        # Al obligar a consultar, Gemini rechaza que además se le fije el formato de la respuesta.
        con_formato = eleccion == "none" or (proveedor.json_con_herramientas and eleccion == "auto")
        mensaje, entrada, salida = self._llamar(cfg.modelo_nombre, proveedor.ajustes, eleccion, con_formato, espera)
        if not mensaje.tool_calls and not con_formato and eleccion != "required":
            restante = espera - (time.monotonic() - inicio)
            if restante <= 0:
                raise TimeoutError("No quedó tiempo para dar formato a la respuesta.")
            mensaje, mas_entrada, mas_salida = self._llamar(
                cfg.modelo_nombre, proveedor.ajustes, "none", True, restante
            )
            entrada, salida = entrada + mas_entrada, salida + mas_salida
        llamadas = [
            Llamada(item.id, item.function.name, json.loads(item.function.arguments or "{}"))
            for item in mensaje.tool_calls or []
        ]
        if llamadas:  # se devuelve completo: Gemini exige recibir de vuelta su firma de razonamiento
            self.mensajes.append(mensaje.model_dump(exclude_none=True))
        return Paso(llamadas, mensaje.content or "", entrada, salida)

    def _llamar(self, modelo: str, ajustes: dict[str, Any], eleccion: str, con_formato: bool, espera: float) -> Any:
        formato = (
            {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "respuesta_nova", "strict": True, "schema": ESQUEMA_RESPUESTA},
                }
            }
            if con_formato
            else {}
        )
        respuesta = self.cliente.with_options(timeout=espera).chat.completions.create(
            model=modelo, messages=self.mensajes, tools=self.herramientas, tool_choice=eleccion, **formato, **ajustes
        )
        uso = respuesta.usage
        return (
            respuesta.choices[0].message,
            int(getattr(uso, "prompt_tokens", 0) or 0),
            int(getattr(uso, "completion_tokens", 0) or 0),
        )

    def agregar_resultado(self, llamada: Llamada, resultado: str) -> None:
        self.mensajes.append({"role": "tool", "tool_call_id": llamada.id, "content": resultado})


def _leer_json(texto: str) -> dict[str, Any]:
    """Algunos modelos envuelven el JSON en un bloque de código."""
    inicio, fin = texto.find("{"), texto.rfind("}")
    return json.loads(texto[inicio : fin + 1] if 0 <= inicio < fin else texto)


def _es_momentaneo(error: Exception) -> bool:
    """Los servicios gratuitos se cortan un instante (502, 503, límite por minuto). El cupo diario agotado no se arregla esperando."""
    if isinstance(error, RateLimitError):
        return "PerDay" not in f"{error} {error.response.text}"  # el motivo solo viene en el cuerpo de la respuesta
    return isinstance(error, (InternalServerError, APIConnectionError))


def conversar(
    mensajes: list[dict[str, Any]],
    herramientas: list[dict[str, Any]],
    ejecutar: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> tuple[dict[str, Any], int, int, list[dict[str, Any]]]:
    """Hasta cuatro rondas de herramientas y una respuesta final. Nunca acepta un dato sin haber consultado."""
    cfg = obtener_configuracion()
    externo = EXTERNOS.get(cfg.modelo_proveedor)
    dialogo = (_Chat if externo and externo.formato == "chat" else _Responses)(_cliente(), mensajes, herramientas)
    pasos: list[dict[str, Any]] = []
    entrada = salida = 0
    inicio = time.monotonic()

    def pedir(eleccion: str) -> Paso:
        nonlocal entrada, salida
        for intento in range(3):
            restante = cfg.modelo_timeout_turno - (time.monotonic() - inicio)
            if restante <= 0:
                raise TimeoutError(f"El turno superó {cfg.modelo_timeout_turno:g} segundos.")
            try:
                paso = dialogo.pedir(eleccion, min(cfg.modelo_timeout_llamada, restante))
                break
            except (InternalServerError, APIConnectionError, RateLimitError) as error:
                if intento == 2 or externo is None or not _es_momentaneo(error):
                    raise
                time.sleep(min(2**intento, max(0, restante)))
        entrada, salida = entrada + paso.entrada, salida + paso.salida
        return paso

    eleccion = "auto"
    for _ in range(4):
        paso = pedir(eleccion)
        if not paso.llamadas:
            datos = _leer_json(paso.texto)
            if pasos or eleccion == "required" or datos.get("tipo") == "aclaracion":
                return datos, entrada, salida, pasos
            eleccion = "required"  # contestó de memoria: se le exige consultar antes de responder
            continue
        eleccion = "auto"
        for llamada in paso.llamadas:
            comienzo = time.monotonic()
            resultado = ejecutar(llamada.nombre, llamada.argumentos)
            pasos.append(
                {
                    "herramienta": llamada.nombre,
                    "argumentos": llamada.argumentos,
                    "resultado": resultado,
                    "ms": int((time.monotonic() - comienzo) * 1000),
                }
            )
            dialogo.agregar_resultado(llamada, json.dumps(resultado, ensure_ascii=False, default=str))
    paso = pedir("none")
    if paso.llamadas:
        raise RuntimeError("La respuesta final solicitó una herramienta.")
    if time.monotonic() - inicio > cfg.modelo_timeout_turno:
        raise TimeoutError(f"El turno superó {cfg.modelo_timeout_turno:g} segundos.")
    return _leer_json(paso.texto), entrada, salida, pasos
