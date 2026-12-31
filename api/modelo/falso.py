from __future__ import annotations

import re
from typing import Any, Callable


def _pregunta(mensajes: list[dict[str, Any]]) -> str:
    usuario = next(
        (mensaje.get("content", "") for mensaje in reversed(mensajes) if mensaje.get("role") == "user"),
        "",
    )
    return str(usuario)


def _llamadas(texto: str) -> list[tuple[str, dict[str, Any]]]:
    pedido = re.search(r"\bP-\d+\b", texto, re.I)
    sku = re.search(r"\bINS-\d+\b", texto, re.I)
    bajo = texto.casefold()
    llamadas: list[tuple[str, dict[str, Any]]] = []
    if re.search(r"\b(registra|crea|abre|levanta)\w*\b.*\b(caso|reclamo|solicitud)\b", bajo):
        tipo = "devolucion" if "devol" in bajo else "garantia" if "garant" in bajo else "producto"
        return [
            (
                "proponer_caso",
                {
                    "accion": "crear",
                    "tipo": tipo,
                    "descripcion": texto,
                    "id_caso": None,
                    "id_pedido": pedido.group(0).upper() if pedido else None,
                },
            )
        ]
    if pedido and ("devol" in bajo or "garant" in bajo):
        tema = "devolucion" if "devol" in bajo else "garantia"
        llamadas.append(("consultar_condiciones", {"tema": tema, "id_pedido": pedido.group(0).upper()}))
    if "devol" in bajo or "garant" in bajo:
        if not llamadas or not pedido:
            tema = "devolucion" if "devol" in bajo else "garantia"
            llamadas.append(("consultar_condiciones", {"tema": tema, "id_pedido": None}))
    llamadas.append(("buscar_documentos", {"consulta": texto, "sku": sku.group(0).upper() if sku else None}))
    return llamadas[:3]


def _bloqueo_sin_verificar(mensajes: list[dict[str, Any]], texto: str) -> bool:
    sistema = str(mensajes[0].get("content", "")) if mensajes else ""
    pide_contrato = re.search(r"\bcl[aá]usula\b|\bcontrato\b", texto, re.I)
    return "Interlocutor: sin verificar." in sistema and bool(pide_contrato)


def _afirmaciones(resultados: list[dict[str, Any]]) -> list[dict[str, Any]]:
    evidencias: dict[str, dict[str, Any]] = {}
    for resultado in resultados:
        for evidencia in resultado.get("evidencias", []):
            evidencias[evidencia["id"]] = evidencia
        pedido = resultado.get("pedido")
        if pedido and "id" in pedido:
            evidencias[pedido["id"]] = pedido
    return [{"texto": evidencia["texto"], "citas": [identificador]} for identificador, evidencia in evidencias.items()]


def conversar(
    mensajes: list[dict[str, Any]],
    herramientas: list[dict[str, Any]],
    ejecutar: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> tuple[dict[str, Any], int, int, list[dict[str, Any]]]:
    texto = _pregunta(mensajes)
    if _bloqueo_sin_verificar(mensajes, texto):
        return (
            {
                "afirmaciones": [],
                "aclaracion": "Verifica a quien llama antes de consultar cláusulas o condiciones.",
                "tipo": "bloqueo",
            },
            0,
            0,
            [],
        )
    disponibles = {herramienta["name"] for herramienta in herramientas}
    pasos = []
    resultados = []
    for nombre, argumentos in _llamadas(texto):
        if nombre not in disponibles:
            continue
        resultado = ejecutar(nombre, argumentos)
        resultados.append(resultado)
        pasos.append({"herramienta": nombre, "argumentos": argumentos, "resultado": resultado, "ms": 0})
    regla_pendiente = any(paso.get("regla", {}).get("estado") == "sin_conclusion" for paso in resultados)
    datos = {
        "afirmaciones": [] if regla_pendiente else _afirmaciones(resultados),
        "aclaracion": (
            "La cobertura del contrato está pendiente; deriva la consulta para confirmar las condiciones."
            if regla_pendiente
            else None
        ),
        "tipo": "derivacion" if regla_pendiente else "respuesta" if resultados else "sin_evidencia",
    }
    if not datos["afirmaciones"] and datos["tipo"] == "respuesta":
        datos["tipo"] = "sin_evidencia"
    return datos, 0, 0, pasos
