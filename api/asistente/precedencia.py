from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Any
from unicodedata import normalize
from zoneinfo import ZoneInfo

from api.busqueda import Evidencia
from api.frescura import frescura


def hoy() -> date:
    return datetime.now(ZoneInfo("America/Mexico_City")).date()


def _parametros(texto: str, base: dict[str, Any] | None = None) -> dict[str, Any]:
    salida = dict(base or {})
    plazo = re.search(r"\b(\d+)\s*(d[ií]as?|mes(?:es)?)\b", texto, re.I)
    if plazo:
        salida["plazo"] = int(plazo.group(1))
        salida["unidad"] = "meses" if plazo.group(2).lower().startswith("mes") else "dias"
    return salida


def _cobertura(con: Any) -> str:
    fila = con.execute("SELECT estado FROM cobertura_contrato WHERE id_cliente=ctx('cliente_activo')").fetchone()
    return fila["estado"] if fila else "pendiente"


def _contrato(con: Any, tema: str) -> list[Evidencia]:
    """Primero la cláusula que fija el plazo; después las demás del mismo tema y contrato, con sus requisitos."""
    filas = con.execute(
        """SELECT c.id_clausula,c.id_contrato,t.titulo,t.version,c.pagina,c.numero,c.texto,c.parametros
        FROM clausula c JOIN contrato t USING(id_contrato)
        WHERE c.id_cliente=ctx('cliente_activo') AND c.tema=%s AND t.vigente_desde<=%s
          AND (t.vigente_hasta IS NULL OR t.vigente_hasta>=%s)
        ORDER BY t.vigente_desde DESC, (c.parametros ? 'plazo') DESC, c.pagina, c.numero""",
        (tema, hoy(), hoy()),
    ).fetchall()
    return [
        Evidencia(
            id=f"CLA:{fila['id_clausula']}",
            tipo="contrato",
            titulo=fila["titulo"],
            version=fila["version"],
            pagina=fila["pagina"],
            seccion=f"{fila['numero']} {(fila['parametros'] or {}).get('titulo', '')}".strip(),
            texto=fila["texto"],
            parametros=_parametros(fila["texto"], fila["parametros"]),
        )
        for fila in filas
        if fila["id_contrato"] == filas[0]["id_contrato"]
    ]


def _politica(con: Any, tema: str) -> Evidencia | None:
    filas = con.execute(
        """SELECT f.id_fragmento,d.titulo,v.version,f.pagina,f.seccion,f.texto,f.parametros
        FROM fragmento f JOIN documento d USING(id_documento)
        JOIN documento_version v USING(id_version)
        WHERE d.tipo='politica' AND v.vigente AND NOT COALESCE((f.parametros->>'revisar')::boolean, false)
          AND (f.tema=%s OR f.tsv @@ websearch_to_tsquery('spanish',sin_tildes(%s)))
        ORDER BY f.id_fragmento LIMIT 6""",
        (tema, tema),
    ).fetchall()
    evidencias = [
        Evidencia(
            id=f"FRG:{fila['id_fragmento']}",
            tipo="politica",
            titulo=fila["titulo"],
            version=fila["version"],
            pagina=fila["pagina"],
            seccion=fila["seccion"],
            texto=fila["texto"],
            parametros=fila["parametros"] or {},
        )
        for fila in filas
    ]
    elegibles = [e for e in evidencias if e.parametros.get("tema") == tema or tema in e.texto.casefold()]
    return next((e for e in elegibles if e.parametros.get("plazo") is not None), None)


def _exclusion(con: Any) -> Evidencia | None:
    fila = con.execute(
        """SELECT f.id_fragmento,d.titulo,v.version,f.pagina,f.seccion,f.texto
        FROM fragmento f JOIN documento d USING(id_documento) JOIN documento_version v USING(id_version)
        WHERE d.tipo='politica' AND v.vigente AND NOT COALESCE((f.parametros->>'revisar')::boolean, false)
          AND d.titulo ILIKE '%%devol%%'
          AND f.tsv @@ websearch_to_tsquery('spanish','excluyen "cadena de frio"')
        ORDER BY f.id_fragmento LIMIT 1"""
    ).fetchone()
    if fila is None:
        return None
    return Evidencia(
        id=f"FRG:{fila['id_fragmento']}",
        tipo="politica",
        titulo=fila["titulo"],
        version=fila["version"],
        pagina=fila["pagina"],
        seccion=fila["seccion"],
        texto=fila["texto"],
    )


def _excluye_frio(con: Any, clausulas: list[Evidencia]) -> Evidencia | None:
    """La política lo dice, pero es interna: si quien pregunta no puede leerla, vale el límite escrito en su contrato."""
    return _exclusion(con) or next((c for c in clausulas if re.search(r"\bno refrigerad", c.texto, re.I)), None)


def _regla(tema: str, estado: str, contrato: Evidencia | None, politica: Evidencia | None) -> dict[str, Any]:
    fuente = contrato or politica
    regla: dict[str, Any] = {
        "tema": tema,
        "manda": "contrato" if contrato else "politica" if politica else None,
        "plazo": fuente.parametros.get("plazo") if fuente else None,
        "unidad": fuente.parametros.get("unidad") if fuente else None,
        "dias_transcurridos": None,
        "dentro_del_plazo": None,
        "fuente": fuente.id if fuente else None,
        "desplazada": politica.id if politica and contrato else None,
        "estado_contrato": estado,
    }
    if estado == "pendiente":
        regla.update(estado="sin_conclusion", fuente=None, manda=None, plazo=None, unidad=None)
    return regla


def vencimiento(entrega: date, plazo: int, unidad: str) -> date:
    if unidad == "dias":
        return entrega + timedelta(days=plazo)
    meses = entrega.month - 1 + plazo
    anio, mes = entrega.year + meses // 12, meses % 12 + 1
    return date(anio, mes, min(entrega.day, monthrange(anio, mes)[1]))


def aviso_por_dano(con: Any) -> Evidencia | None:
    fila = con.execute(
        """SELECT f.id_fragmento,d.titulo,v.version,f.pagina,f.seccion,f.texto,f.parametros
        FROM fragmento f JOIN documento d USING(id_documento) JOIN documento_version v USING(id_version)
        WHERE d.tipo='politica' AND v.vigente AND NOT COALESCE((f.parametros->>'revisar')::boolean, false)
          AND f.tsv @@ websearch_to_tsquery('spanish',sin_tildes('daño embalaje reporta'))
        ORDER BY f.id_fragmento LIMIT 1"""
    ).fetchone()
    if fila is None:
        return None
    return Evidencia(
        id=f"FRG:{fila['id_fragmento']}",
        tipo="politica",
        titulo=fila["titulo"],
        version=fila["version"],
        pagina=fila["pagina"],
        seccion=fila["seccion"],
        texto=fila["texto"],
        parametros=_parametros(fila["texto"], fila["parametros"]),
    )


def _aplicar_pedido(
    con: Any, id_pedido: str, tema: str, regla: dict[str, Any], clausulas: list[Evidencia]
) -> list[Evidencia]:
    fila = con.execute(
        """SELECT p.id_pedido,p.estatus,p.fecha_entrega_real,p.corte_origen,p.sku,pr.cadena_frio
        FROM pedido p JOIN producto pr USING(sku) WHERE p.id_pedido=%s""",
        (id_pedido,),
    ).fetchone()
    if fila is None:
        return []
    evidencia = Evidencia(
        id=f"PED:{fila['id_pedido']}",
        tipo="pedido",
        titulo="Pedido ERP",
        texto=f"Pedido {fila['id_pedido']}, producto {fila['sku']}. "
        + (
            f"Entregado el {fila['fecha_entrega_real']:%d/%m/%Y}."
            if fila["fecha_entrega_real"]
            else "Sin fecha de entrega real."
        ),
    )
    exclusion = _excluye_frio(con, clausulas) if tema == "devolucion" and fila["cadena_frio"] else None
    if exclusion:
        regla.update(
            manda="exclusion_cadena_frio",
            estado="excluido",
            plazo=None,
            unidad=None,
            desplazada=None,
            fuente=exclusion.id,
        )
        return [e for e in (exclusion, evidencia) if e not in clausulas]
    if not fila["fecha_entrega_real"] and frescura(fila["corte_origen"]) == "vencida":
        regla["dato_vencido"] = True
    elif fila["estatus"] == "cancelado" and not fila["fecha_entrega_real"]:
        regla["estado"] = "cancelado"
    elif not fila["fecha_entrega_real"]:
        regla["sin_entrega"] = True
    elif regla["plazo"] is not None:
        vence = vencimiento(fila["fecha_entrega_real"], regla["plazo"], regla["unidad"])
        regla.update(
            dias_transcurridos=(hoy() - fila["fecha_entrega_real"]).days,
            vence=vence.isoformat(),
            dentro_del_plazo=hoy() <= vence,
        )
    return [evidencia]


def politica_general(con: Any, tema: str) -> Evidencia | None:
    return _politica(con, tema)


_GENERICAS = {"caja", "talla", "solucion", "refrigerada"}


def _raices(texto: str) -> set[str]:
    plano = "".join(c for c in normalize("NFD", texto.casefold()) if c.isalnum() or c == " ")
    return {p[:6] for p in plano.split() if len(p) >= 5 and p not in _GENERICAS}


def productos_nombrados(con: Any, texto: str) -> dict[str, bool]:
    """Productos que la pregunta menciona por código o por una palabra que solo tiene ese producto: sku y si es de frío."""
    codigos, dichas = {c.upper() for c in re.findall(r"\bINS-\d+\b", texto, re.I)}, _raices(texto)
    filas = [
        (f["sku"], f["cadena_frio"], _raices(f["nombre"]))
        for f in con.execute("SELECT sku,nombre,cadena_frio FROM producto").fetchall()
    ]
    return {
        sku: frio
        for sku, frio, raices in filas
        if sku in codigos or any(sum(r in otras for _, _, otras in filas) == 1 for r in raices & dichas)
    }


def calcular_aviso_de_dano(con: Any, id_pedido: str) -> tuple[dict[str, Any], list[Evidencia]]:
    """Avisar de un empaque dañado tiene su propio plazo en la política, distinto de devolver o reclamar garantía."""
    aviso = aviso_por_dano(con)
    regla = _regla("aviso_dano", "verificado", None, aviso)
    return regla, [*([aviso] if aviso else []), *_aplicar_pedido(con, id_pedido, "aviso_dano", regla, [])]


def calcular(con: Any, tema: str, id_pedido: str | None = None) -> tuple[dict[str, Any], list[Evidencia]]:
    estado = _cobertura(con)
    clausulas = _contrato(con, tema) if estado == "verificado" else []
    contrato = clausulas[0] if clausulas else None
    politica = _politica(con, tema)
    regla = _regla(tema, estado, contrato, politica)
    evidencias = [e for e in (contrato, politica, *clausulas[1:]) if e is not None]
    if estado == "pendiente":
        return regla, evidencias
    if id_pedido:
        evidencias.extend(_aplicar_pedido(con, id_pedido, tema, regla, clausulas))
    elif tema == "devolucion" and regla["fuente"]:
        exclusion = _excluye_frio(con, clausulas)
        if exclusion:
            if exclusion not in evidencias:
                evidencias.append(exclusion)
            regla["exclusion"] = exclusion.id
    return regla, evidencias
