from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from api.modelo.vectores import modelo_de_vectores, vectorizar_si_disponible


class Evidencia(BaseModel):
    id: str
    tipo: str
    titulo: str
    version: int | None = None
    pagina: int | None = None
    seccion: str | None = None
    texto: str
    parametros: dict[str, Any] = Field(default_factory=dict)
    posiciones: dict[str, int | None] = Field(default_factory=dict)


def _limpiar(texto: str) -> str:
    return re.sub(r"[^\w\s]", " ", texto, flags=re.UNICODE).strip()


def _filas(con: Any, sql: str, parametros: tuple[Any, ...]) -> list[dict[str, Any]]:
    return con.execute(sql, parametros).fetchall()


def _terminos(con: Any, texto: str, orden: list[tuple[str, dict[str, Any]]]) -> dict[str, int]:
    filas = _filas(
        con,
        """
        SELECT f.id_fragmento AS id, cardinality(ARRAY(
            SELECT unnest(tsvector_to_array(f.tsv)) INTERSECT
            SELECT unnest(tsvector_to_array(to_tsvector('spanish', sin_tildes(%s)))))) AS n
        FROM fragmento f WHERE f.id_fragmento = ANY(%s)""",
        (texto, [clave[4:] for clave, _ in orden]),
    )
    return {f"FRG:{fila['id']}": fila["n"] for fila in filas}


def buscar(
    con: Any, texto: str, sku: str | None = None, tipo: str | None = None, k: int = 6, con_vector: bool = True
) -> list[Evidencia]:
    limite = max(1, min(k, 30))
    vectores = vectorizar_si_disponible([texto], es_pregunta=True) if con_vector else None
    vector = vectores[0] if vectores else None
    filtros_frag = (
        " AND d.tipo IN ('ficha','politica') AND (%s::text IS NULL OR d.sku = %s) AND (%s::text IS NULL OR d.tipo = %s)"
    )
    filtros_frag += (
        " AND NOT COALESCE((f.parametros->>'revisar')::boolean, false)"  # una cifra dudosa del OCR no se cita
    )
    params_frag: tuple[Any, ...] = (texto, texto, sku, sku, tipo, tipo, limite)
    sql_texto = (
        """SELECT f.id_fragmento AS id, d.tipo, d.titulo, v.version, f.pagina,
        f.seccion, f.texto, f.parametros,
        row_number() OVER (ORDER BY ts_rank_cd(f.tsv, websearch_to_tsquery('spanish', sin_tildes(%s))) DESC, f.id_fragmento) AS posicion
        FROM fragmento f JOIN documento d ON d.id_documento=f.id_documento
        JOIN documento_version v ON v.id_version=f.id_version AND v.vigente
        WHERE f.tsv @@ websearch_to_tsquery('spanish', sin_tildes(%s))"""
        + filtros_frag
        + " ORDER BY posicion LIMIT %s"
    )
    palabras = [palabra for palabra in re.findall(r"[\w]+", _limpiar(texto)) if len(palabra) > 2]
    if palabras:
        alterno = " | ".join(palabras)
        if not _filas(con, sql_texto, params_frag[:-1] + (limite,)):
            sql_texto = sql_texto.replace(
                "websearch_to_tsquery('spanish', sin_tildes(%s))", "to_tsquery('spanish', sin_tildes(%s))", 2
            )
            params_frag = (alterno, alterno, sku, sku, tipo, tipo, limite)
    filas_texto = _filas(con, sql_texto, params_frag)
    filas_vector: list[dict[str, Any]] = []
    if vector is not None:
        vector_sql = "[" + ",".join(f"{valor:.8f}" for valor in vector) + "]"
        sql_vector = (
            """SELECT f.id_fragmento AS id, d.tipo, d.titulo, v.version, f.pagina,
            f.seccion, f.texto, f.parametros,
            row_number() OVER (ORDER BY f.embedding <=> %s::vector, f.id_fragmento) AS posicion
            FROM fragmento f JOIN documento d ON d.id_documento=f.id_documento
            JOIN documento_version v ON v.id_version=f.id_version AND v.vigente
        WHERE f.embedding IS NOT NULL AND f.embedding_modelo = %s"""
            + filtros_frag
            + " ORDER BY posicion LIMIT %s"
        )
        filas_vector = _filas(con, sql_vector, (vector_sql, modelo_de_vectores(), sku, sku, tipo, tipo, limite))
    rankings: dict[str, dict[str, Any]] = {}
    listas = [(filas_texto, "texto")]
    if con_vector:
        listas.append((filas_vector, "vector"))
    for lista, nombre in listas:
        for fila in lista:
            clave = f"FRG:{fila['id']}"
            acumulado = rankings.setdefault(
                clave, {"fila": fila, "score": 0.0, "posiciones": {"texto": None, "vector": None}}
            )
            acumulado["score"] += 1 / (60 + int(fila["posicion"]))
            acumulado["posiciones"][nombre] = int(fila["posicion"])
    orden = sorted(rankings.items(), key=lambda item: (-item[1]["score"], item[0]))[:limite]
    terminos = _terminos(con, texto, orden)
    for clave, dato in orden:
        dato["posiciones"]["terminos"] = terminos.get(clave, 0)
    return [
        Evidencia(
            id=identificador,
            tipo=dato["fila"]["tipo"],
            titulo=dato["fila"]["titulo"],
            version=dato["fila"]["version"],
            pagina=dato["fila"]["pagina"],
            seccion=dato["fila"]["seccion"],
            texto=dato["fila"]["texto"],
            parametros=dato["fila"]["parametros"] or {},
            posiciones=dato["posiciones"],
        )
        for identificador, dato in orden
    ]
