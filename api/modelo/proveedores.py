from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Proveedor:
    url: str
    formato: str
    variable_clave: str
    variable_modelo: str
    modelo: str
    vectores: str | None = None
    ajustes: dict[str, Any] = field(default_factory=dict)
    # Algunos servicios no aceptan pedir herramientas y una respuesta JSON fija en la misma llamada.
    json_con_herramientas: bool = True
    espera_llamada: float = 12
    espera_turno: float = 25


EXTERNOS: dict[str, Proveedor] = {
    "openai": Proveedor(
        url="",
        formato="responses",
        variable_clave="MODELO_CLAVE",
        variable_modelo="MODELO_NOMBRE",
        modelo="gpt-6.1-terra",
        vectores="text-embedding-3-large",
    ),
    "gemini": Proveedor(
        url="https://generativelanguage.googleapis.com/v1beta/openai/",
        formato="chat",
        variable_clave="GEMINI_CLAVE",
        variable_modelo="GEMINI_MODELO",
        modelo="gemini-3.5-flash-lite",
        vectores="gemini-embedding-2",
        ajustes={"reasoning_effort": "minimal"},
        espera_llamada=20,
        espera_turno=40,
    ),
    "nvidia": Proveedor(
        url="https://integrate.api.nvidia.com/v1",
        formato="chat",
        variable_clave="NVIDIA_CLAVE",
        variable_modelo="NVIDIA_MODELO",
        modelo="z-ai/glm-5.3-flash",
        ajustes={"temperature": 0, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
        json_con_herramientas=False,
        espera_llamada=30,
        espera_turno=60,
    ),
}
