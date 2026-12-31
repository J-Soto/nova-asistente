from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from api.asistente.cierre import habla_de_dano, pregunta_por_frio
from api.asistente.nombres import patron, restaurar
from api.asistente.precedencia import (
    aviso_por_dano,
    calcular,
    calcular_aviso_de_dano,
    politica_general,
    productos_nombrados,
)
from api.busqueda import Evidencia, buscar
from api.frescura import frescura
from api.nucleo.auditoria import registrar
from api.nucleo.config import obtener_configuracion
from api.nucleo.db import sesion_app
from api.nucleo.errores import ErrorNova

logger = logging.getLogger(__name__)
# Algunos modelos abiertos escriben la palabra en lugar del valor nulo.
_VACIOS = ("", "None", "null")
_SKU = re.compile(r"INS-\d+")


def sin_vacios(args: dict[str, Any]) -> dict[str, Any]:
    limpios = {clave: None if valor in _VACIOS else valor for clave, valor in args.items()}
    return {
        clave: valor.strip().upper() if clave in ("id_pedido", "id_caso") and isinstance(valor, str) else valor
        for clave, valor in limpios.items()
    }


HERRAMIENTAS = [
    {
        "type": "function",
        "name": "buscar_candidatos_cliente",
        "description": "Busca clientes visibles por nombre o código cuando no hay cliente activo.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"texto": {"type": "string"}},
            "required": ["texto"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "buscar_documentos",
        "description": "Busca en fichas técnicas y políticas generales. No contiene contratos ni pedidos.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"consulta": {"type": "string"}, "sku": {"type": ["string", "null"]}},
            "required": ["consulta", "sku"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "consultar_condiciones",
        "description": "Plazo de devolución o garantía del cliente activo: contrato, política y cuál manda, con el cálculo de días si se indica un pedido.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "tema": {"type": "string", "enum": ["devolucion", "garantia"]},
                "id_pedido": {"type": ["string", "null"]},
            },
            "required": ["tema", "id_pedido"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "consultar_pedido",
        "description": "Estado, entrega y monto de un pedido del cliente activo.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"id_pedido": {"type": "string"}},
            "required": ["id_pedido"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "proponer_caso",
        "description": "Prepara un borrador de caso para que el agente lo revise y confirme. No guarda nada.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["crear", "actualizar"]},
                "tipo": {"type": "string", "enum": ["devolucion", "garantia", "producto", "entrega"]},
                "descripcion": {"type": "string"},
                "id_pedido": {"type": ["string", "null"]},
                "id_caso": {"type": ["string", "null"]},
            },
            "required": ["accion", "tipo", "descripcion", "id_pedido", "id_caso"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "derivar",
        "description": "Pasa la consulta a una persona: solo si lo piden o hay riesgo para la salud.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"motivo": {"type": "string"}},
            "required": ["motivo"],
            "additionalProperties": False,
        },
    },
]


@dataclass
class Ejecucion:
    para_modelo: dict[str, Any]
    para_pantalla: dict[str, Any]
    evidencias: list[Evidencia] = field(default_factory=list)
    regla: dict[str, Any] | None = None


def _ocultar(texto: str, clientes: list[tuple[str, str]]) -> str:
    salida = texto
    for nombre, _ in sorted(clientes, key=lambda item: len(item[0]), reverse=True):
        salida = patron(nombre).sub("CLIENTE_ACTIVO", salida)
    return salida


def _anonimizar(evidencia: Evidencia, clientes: list[tuple[str, str]]) -> dict[str, Any]:
    salida = evidencia.model_dump()
    salida["texto"] = _ocultar(evidencia.texto, clientes)
    salida["titulo"] = _ocultar(evidencia.titulo, clientes)
    return salida


def _buscar_documentos(
    con: Any, args: dict[str, Any], conversacion: dict[str, Any], residencia: str, solo_texto: bool
) -> Ejecucion:
    externo_sin_aprobar = obtener_configuracion().vectores_externos and residencia != "aprobada"
    con_vector = not externo_sin_aprobar and not solo_texto
    sku = str(args.get("sku") or "").strip().upper()
    if not _SKU.fullmatch(sku):  # Un nombre de producto no debe restringir la búsqueda por SKU.
        sku = None
    evidencias = buscar(con, args["consulta"], sku=sku, con_vector=con_vector)
    segura = [_anonimizar(e, conversacion["clientes_visibles"]) for e in evidencias]
    return Ejecucion({"evidencias": segura}, {"evidencias": [e.model_dump() for e in evidencias]}, evidencias)


def _plazo_en_palabras(regla: dict[str, Any]) -> str:
    unidad = "días naturales" if regla["unidad"] == "dias" else "meses"
    return f"{regla['plazo']} {unidad}, según {'contrato' if regla['manda'] == 'contrato' else 'política'}"


def _estado_del_plazo(regla: dict[str, Any]) -> str:
    vence = datetime.fromisoformat(regla["vence"])
    if not regla["dentro_del_plazo"]:
        return f"Fuera del plazo: venció el {vence:%d/%m/%Y}."
    if regla["unidad"] == "meses":
        return f"Dentro del plazo. Vence el {vence:%d/%m/%Y}."
    quedan = regla["plazo"] - regla["dias_transcurridos"]
    return f"Dentro del plazo. {'Queda' if quedan == 1 else 'Quedan'} {quedan} {'día' if quedan == 1 else 'días'}: vence el {vence:%d/%m/%Y}."


def _texto_regla(regla: dict[str, Any], evidencias: list[Evidencia], tema: str) -> Evidencia:
    pedido = next((e for e in evidencias if e.id.startswith("PED:")), None)
    if regla.get("estado") == "sin_conclusion":
        texto = "La cobertura del contrato está pendiente. No hay una conclusión sobre las condiciones."
    elif regla.get("manda") == "exclusion_cadena_frio":
        texto = (
            f"{pedido.texto if pedido else ''} Es un producto de cadena de frío: queda excluido de devolución.".strip()
        )
    elif regla.get("estado") == "cancelado":
        texto = "El pedido está cancelado y no se entregó: no hay plazo que contar."
    elif regla.get("plazo") is None:
        texto = "Ninguna de las fuentes disponibles fija ese plazo."
    elif regla.get("dato_vencido"):
        texto = (
            "La última copia del ERP tiene más de 4 horas: confirma en el ERP si el pedido ya se entregó. "
            f"Plazo aplicable: {_plazo_en_palabras(regla)}."
        )
    elif regla.get("sin_entrega"):
        texto = f"El pedido no tiene fecha de entrega, así que el plazo todavía no corre. Plazo aplicable: {_plazo_en_palabras(regla)}."
    elif regla.get("dias_transcurridos") is not None:
        dias = regla["dias_transcurridos"]
        texto = (
            f"Entregado hace {dias} {'día' if dias == 1 else 'días'}. "
            f"Plazo aplicable: {_plazo_en_palabras(regla)}. {_estado_del_plazo(regla)}"
        )
    else:
        texto = f"Plazo aplicable: {_plazo_en_palabras(regla)}."
        if regla.get("por_frio"):
            texto = (
                "Los productos de cadena de frío quedan excluidos de devolución. "
                f"El plazo de {_plazo_en_palabras(regla)}, es solo para los demás productos."
            )
        elif regla.get("exclusion"):
            texto += " No incluye productos de cadena de frío: quedan excluidos de devolución."
    return Evidencia(id=f"CAL:{tema}", tipo="regla", titulo="Cálculo del plazo", texto=texto)


def _condiciones(con: Any, args: dict[str, Any], conversacion: dict[str, Any]) -> Ejecucion:
    if not conversacion["id_cliente"]:  # sin cliente no hay contrato que comparar: solo se informa la política
        politica = politica_general(con, args["tema"])
        if politica is None:
            return Ejecucion({"error": "falta_cliente"}, {"error": "falta_cliente"})
        return Ejecucion({"evidencias": [politica.model_dump()]}, {"evidencias": [politica.model_dump()]}, [politica])
    if not conversacion["interlocutor_verificado"]:
        error = {"error": "falta_verificar"}
        return Ejecucion(error, error)
    pregunta = conversacion.get("pregunta", "")
    nombrados = productos_nombrados(con, pregunta)
    if args.get("id_pedido") and nombrados:
        pedido = con.execute("SELECT sku FROM pedido WHERE id_pedido=%s", (args["id_pedido"],)).fetchone()
        if pedido and pedido["sku"] not in nombrados:  # el plazo sería de otro producto
            error = {
                "error": "producto_no_coincide",
                "mensaje": f"El pedido {args['id_pedido']} es de {pedido['sku']}, no de "
                f"{' ni '.join(sorted(nombrados))}. ¿Cuál de los dos necesitas consultar?",
            }
            return Ejecucion(error, error)
    if args["tema"] == "aviso_dano":
        regla, evidencias = calcular_aviso_de_dano(con, args["id_pedido"])
    else:
        regla, evidencias = calcular(con, args["tema"], args.get("id_pedido"))
    if args.get("id_pedido") and not any(e.id == f"PED:{args['id_pedido']}" for e in evidencias):
        pedido = _consultar_pedido(con, args["id_pedido"])
        if not pedido.evidencias:  # sin el pedido, un plazo general se leería como su respuesta
            return pedido
        evidencias.extend(pedido.evidencias)
    if regla.get("exclusion") and (pregunta_por_frio(pregunta) or any(nombrados.values())):
        regla["por_frio"] = True
    if habla_de_dano(pregunta) and args["tema"] != "aviso_dano":
        aviso = aviso_por_dano(con)
        if aviso:  # avisar del daño tiene su propio plazo, aparte del de devolución
            regla["aviso_dano"] = aviso.id
            if all(e.id != aviso.id for e in evidencias):
                evidencias.append(aviso)
    calculada = _texto_regla(regla, evidencias, args["tema"])
    evidencias = [*evidencias, calculada]
    modelo = {"regla": regla, "evidencias": [_anonimizar(e, conversacion["clientes_visibles"]) for e in evidencias]}
    pantalla = {"regla": regla, "evidencias": [e.model_dump() for e in evidencias]}
    return Ejecucion(modelo, pantalla, evidencias, regla)


def _hora_mexico(valor: Any) -> str:
    if not isinstance(valor, datetime):
        return str(valor)
    zona = ZoneInfo("America/Mexico_City")
    return valor.replace(tzinfo=zona).isoformat() if valor.tzinfo is None else valor.astimezone(zona).isoformat()


def _texto_pedido(fila: dict[str, Any]) -> str:
    hora = f"{datetime.fromisoformat(_hora_mexico(fila['corte_origen'])):%d/%m/%Y %H:%M}, hora de México"
    estado = frescura(fila["corte_origen"])
    if estado == "vencida":
        return (
            f"Pedido {fila['id_pedido']}, producto {fila['sku']}. La última copia del ERP es del {hora}, hace más de 4 horas: "
            "confirma el estado en el ERP antes de responder."
        )
    partes = [f"Pedido {fila['id_pedido']}, producto {fila['sku']}: {fila['estatus']}."]
    if fila["fecha_entrega_real"]:
        partes.append(f"Entregado el {fila['fecha_entrega_real']:%d/%m/%Y}.")
    elif fila["fecha_estimada_entrega"]:
        partes.append(f"Entrega estimada el {fila['fecha_estimada_entrega']:%d/%m/%Y}.")
    partes.append(
        f"Monto {fila['monto']:,.2f} MXN. Datos del ERP a las {_hora_mexico(fila['corte_origen'])[11:16]}, hora de México."
    )
    if estado == "atrasada":
        partes.append("El dato tiene más de 30 minutos.")
    return " ".join(partes)


def _consultar_pedido(con: Any, id_pedido: str) -> Ejecucion:
    if _SKU.fullmatch(id_pedido.strip().upper()):
        error = {"error": "es_un_producto_usa_buscar_documentos"}
        return Ejecucion(error, error)
    fila = con.execute(
        """SELECT p.id_pedido,p.estatus,p.fecha_entrega_real,p.fecha_estimada_entrega,p.monto,
        p.sku,p.corte_origen FROM pedido p WHERE p.id_pedido=%s""",
        (id_pedido,),
    ).fetchone()
    if fila is None:
        error = {"error": "pedido_no_encontrado"}
        return Ejecucion(error, error)
    evidencia = Evidencia(
        id=f"PED:{fila['id_pedido']}",
        tipo="pedido",
        titulo="Pedido ERP",
        texto=_texto_pedido(fila),
    )
    pedido = {
        "id_pedido": fila["id_pedido"],
        "estatus": None if frescura(fila["corte_origen"]) == "vencida" else fila["estatus"],
        "fecha_entrega_real": fila["fecha_entrega_real"],
        "fecha_estimada_entrega": fila["fecha_estimada_entrega"],
        "monto": str(fila["monto"]),
        "sku": fila["sku"],
        "corte_origen": _hora_mexico(fila["corte_origen"]),
    }
    return Ejecucion(
        {"pedido": evidencia.model_dump()}, {"pedido": pedido, "evidencias": [evidencia.model_dump()]}, [evidencia]
    )


def _despachar(
    con: Any,
    nombre: str,
    args: dict[str, Any],
    conversacion: dict[str, Any],
    traza: UUID,
    residencia: str,
    solo_texto: bool,
) -> Ejecucion:
    if nombre == "buscar_documentos":
        return _buscar_documentos(con, args, conversacion, residencia, solo_texto)
    if nombre == "consultar_condiciones":
        return _condiciones(con, args, conversacion)
    if nombre == "consultar_pedido":
        return _consultar_pedido(con, args["id_pedido"])
    if nombre == "buscar_candidatos_cliente":
        filas = con.execute(
            """SELECT id_cliente,razon_social,region,tipo_contrato FROM cliente
            WHERE strpos(sin_tildes(razon_social), sin_tildes(%s)) > 0 OR id_cliente=upper(trim(%s))
            ORDER BY length(razon_social),id_cliente LIMIT 5""",
            (args["texto"], args["texto"]),
        ).fetchall()
        candidatos = [dict(fila) for fila in filas]
        return Ejecucion({"cantidad": len(candidatos)}, {"candidatos": candidatos})
    if nombre == "proponer_caso":
        from api.casos import proponer

        borrador = proponer(
            con,
            conversacion,
            traza,
            args["accion"],
            args["tipo"],
            restaurar(args["descripcion"], conversacion),
            args["id_pedido"],
            args["id_caso"],
            cambia_tipo=bool(re.search(r"\btipo\b", conversacion.get("pregunta", ""), re.I)),
        )
        reducida = {
            "accion": borrador["accion"],
            "tipo": borrador["tipo"],
            "parecidos": len(borrador.get("parecidos", [])),
        }
        return Ejecucion(reducida, {"borrador": borrador})
    if nombre == "derivar":
        return Ejecucion({"derivar": True}, {"derivar": True, "motivo": args["motivo"]})
    return Ejecucion({"error": "herramienta_desconocida"}, {"error": "herramienta_desconocida"})


def _registrar_error(
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    nombre: str,
    args: dict[str, Any],
    error: str,
    ms: int,
    solicitado_por: str,
) -> None:
    with sesion_app(actor, conversacion["id_cliente"]) as con:
        registrar(
            con,
            traza,
            actor,
            "herramienta_asistente",
            id_cliente=conversacion["id_cliente"],
            solicitado_por=solicitado_por,
            ejecutado_por="sistema",
            herramienta=nombre,
            argumentos=args,
            resultado={"error": error},
            ms=ms,
        )


def _resumen(resultado: Ejecucion) -> dict[str, Any]:
    modelo = resultado.para_modelo
    if "error" in modelo:
        return {"error": modelo["error"]}
    evidencias = modelo.get("evidencias", [])
    resumen: dict[str, Any] = {"evidencias": [e["id"] for e in evidencias]}
    if "regla" in modelo:
        resumen["regla"] = {
            "tema": modelo["regla"].get("tema"),
            "manda": modelo["regla"].get("manda"),
            "fuente": modelo["regla"].get("fuente"),
            "estado": modelo["regla"].get("estado"),
        }
    if "cantidad" in modelo:
        resumen["candidatos"] = modelo["cantidad"]
    if "pedido" in modelo:
        resumen["pedido"] = modelo["pedido"].get("id")
    borrador = resultado.para_pantalla.get("borrador")
    if borrador:
        resumen["id_operacion"] = borrador.get("id_operacion")
        resumen["parecidos"] = len(borrador.get("parecidos", []))
    return resumen


def ejecutar(
    nombre: str,
    args: dict[str, Any],
    actor: str,
    conversacion: dict[str, Any],
    traza: UUID,
    residencia: str,
    solo_texto: bool = False,
    solicitado_por: str = "ia",
) -> tuple[Ejecucion, int]:
    inicio = time.monotonic()
    args = sin_vacios(args)
    try:
        with sesion_app(actor, conversacion["id_cliente"], conversacion["interlocutor_verificado"]) as con:
            resultado = _despachar(con, nombre, args, conversacion, traza, residencia, solo_texto)
            ms = int((time.monotonic() - inicio) * 1000)
            resumen = _resumen(resultado)
            registrar(
                con,
                traza,
                actor,
                "herramienta_asistente",
                id_cliente=conversacion["id_cliente"],
                solicitado_por=solicitado_por,
                ejecutado_por="sistema",
                herramienta=nombre,
                argumentos=args,
                resultado=resumen,
                ms=ms,
            )
            return resultado, ms
    except ErrorNova as error:
        logger.warning("Herramienta %s devolvió %s", nombre, error.tipo)
        salida, ms = Ejecucion({"error": error.tipo}, {"error": error.tipo}), int((time.monotonic() - inicio) * 1000)
        _registrar_error(actor, conversacion, traza, nombre, args, error.tipo, ms, solicitado_por)
        return salida, ms
    except Exception:
        logger.exception("Falló la herramienta %s", nombre)
        salida, ms = Ejecucion({"error": "interno"}, {"error": "interno"}), int((time.monotonic() - inicio) * 1000)
        _registrar_error(actor, conversacion, traza, nombre, args, "interno", ms, solicitado_por)
        return salida, ms
