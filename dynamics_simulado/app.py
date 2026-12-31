from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response, status
from pydantic import BaseModel
from starlette.responses import StreamingResponse

RUTA_BD = Path(os.environ.get("CRM_SQLITE") or Path(__file__).resolve().parents[1] / ".datos" / "crm.sqlite")
app = FastAPI(title="Dynamics simulado")


class DatosCaso(BaseModel):
    id_cliente: str
    huella: str
    contenido: dict[str, Any]


@contextmanager
def _conexion():
    RUTA_BD.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(RUTA_BD, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS caso (
        id INTEGER PRIMARY KEY AUTOINCREMENT, id_caso TEXT UNIQUE NOT NULL,
        id_externo TEXT UNIQUE NOT NULL, id_cliente TEXT NOT NULL, huella TEXT NOT NULL,
        contenido TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)""")
    try:
        con.execute("BEGIN IMMEDIATE")  # dos primeras peticiones a la vez no siembran dos veces
        if con.execute("SELECT COUNT(*) FROM caso").fetchone()[0] == 0:
            _sembrar(con)
        con.commit()
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _autorizada(clave: str | None) -> None:
    esperada = os.environ.get("CRM_CLAVE") or "nova-crm-demo"
    if not hmac.compare_digest((clave or "").encode(), esperada.encode()):
        raise HTTPException(401, detail={"error": {"tipo": "no_autorizado", "mensaje": "Clave CRM inválida."}})


def _salida(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id_caso": row["id_caso"],
        "id_externo": row["id_externo"],
        "id_cliente": row["id_cliente"],
        "huella": row["huella"],
        "contenido": json.loads(row["contenido"]),
        "version": row["version"],
    }


def _sembrar(con: sqlite3.Connection) -> None:
    iniciales = [
        (
            "CAS-2001",
            "seed-CAS-2001",
            "ACC-501",
            {
                "tipo": "producto",
                "descripcion": "Consulta por una caja con el empaque dañado",
                "estatus": "abierto",
                "agente": "A-17",
                "fecha": "2026-11-18",
                "id_pedido": "P-1001",
            },
        ),
        (
            "CAS-2002",
            "seed-CAS-2002",
            "ACC-502",
            {
                "tipo": "garantia",
                "descripcion": "Seguimiento por una falla de fabricación en un insumo recibido",
                "estatus": "cerrado",
                "agente": "A-17",
                "fecha": "2026-12-02",
                "id_pedido": None,
            },
        ),
        (
            "CAS-2003",
            "seed-CAS-2003",
            "ACC-503",
            {
                "tipo": "entrega",
                "descripcion": "Consulta sobre la fecha estimada de entrega del pedido",
                "estatus": "abierto",
                "agente": "A-28",
                "fecha": "2026-12-14",
                "id_pedido": None,
            },
        ),
    ]
    for numero, externo, cliente, contenido in iniciales:
        huella = hashlib.sha256(
            json.dumps(contenido, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        con.execute(
            "INSERT INTO caso(id_caso,id_externo,id_cliente,huella,contenido) VALUES(?,?,?,?,?)",
            (numero, externo, cliente, huella, json.dumps(contenido, ensure_ascii=False)),
        )


@app.get("/casos")
def listar(
    id_cuenta: str | None = None,
    id_pedido: str | None = None,
    estatus: str | None = None,
    x_clave: str | None = Header(None, alias="X-Clave"),
) -> list[dict[str, Any]]:
    _autorizada(x_clave)
    with _conexion() as con:
        rows = con.execute("SELECT * FROM caso ORDER BY id").fetchall()
    salida = [_salida(row) for row in rows]
    return [
        c
        for c in salida
        if (id_cuenta is None or c["id_cliente"] == id_cuenta)
        and (id_pedido is None or c["contenido"].get("id_pedido") == id_pedido)
        and (estatus is None or c["contenido"].get("estatus") == estatus)
    ]


@app.get("/casos/numero/{id_caso}")
def por_numero(id_caso: str, response: Response, x_clave: str | None = Header(None, alias="X-Clave")) -> dict[str, Any]:
    _autorizada(x_clave)
    with _conexion() as con:
        row = con.execute("SELECT * FROM caso WHERE id_caso=?", (id_caso,)).fetchone()
    if row is None:
        raise HTTPException(404, detail={"error": {"tipo": "no_encontrado", "mensaje": "Caso inexistente."}})
    response.headers["ETag"] = f'"{row["version"]}"'
    return _salida(row)


@app.get("/casos/{id_externo}")
def por_clave(
    id_externo: str, response: Response, x_clave: str | None = Header(None, alias="X-Clave")
) -> dict[str, Any]:
    _autorizada(x_clave)
    with _conexion() as con:
        row = con.execute("SELECT * FROM caso WHERE id_externo=?", (id_externo,)).fetchone()
    if row is None:
        raise HTTPException(404, detail={"error": {"tipo": "no_encontrado", "mensaje": "Caso inexistente."}})
    response.headers["ETag"] = f'"{row["version"]}"'
    return _salida(row)


@app.put("/casos/{id_externo}", status_code=status.HTTP_201_CREATED)
def crear(
    id_externo: str,
    datos: DatosCaso,
    response: Response,
    if_none_match: str | None = Header(None, alias="If-None-Match"),
    x_simular: str | None = Header(None, alias="X-Simular"),
    x_clave: str | None = Header(None, alias="X-Clave"),
) -> dict[str, Any]:
    _autorizada(x_clave)
    if x_simular == "limite":
        raise HTTPException(
            429, headers={"Retry-After": "2"}, detail={"error": {"tipo": "limite", "mensaje": "Límite temporal."}}
        )
    if if_none_match != "*":
        raise HTTPException(
            428, detail={"error": {"tipo": "precondicion_requerida", "mensaje": "Se requiere If-None-Match: *."}}
        )
    with _conexion() as con:
        con.execute("BEGIN IMMEDIATE")
        anterior = con.execute("SELECT * FROM caso WHERE id_externo=?", (id_externo,)).fetchone()
        if anterior is not None:
            raise HTTPException(412, detail={"error": {"tipo": "ya_existe", "mensaje": "La clave externa ya existe."}})
        mayor = con.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id_caso,5) AS INTEGER)),2000) FROM caso").fetchone()[0]
        numero = f"CAS-{mayor + 1}"
        con.execute(
            "INSERT INTO caso(id_caso,id_externo,id_cliente,huella,contenido) VALUES(?,?,?,?,?)",
            (numero, id_externo, datos.id_cliente, datos.huella, json.dumps(datos.contenido, ensure_ascii=False)),
        )
        row = con.execute("SELECT * FROM caso WHERE id_externo=?", (id_externo,)).fetchone()
    response.headers["ETag"] = '"1"'
    if x_simular == "cortar_respuesta":

        async def interrumpir() -> Any:
            raise OSError("corte simulado después de persistir el caso")
            yield b""

        return StreamingResponse(interrumpir(), media_type="application/json")
    return _salida(row)


@app.patch("/casos/numero/{id_caso}")
def actualizar(
    id_caso: str,
    datos: DatosCaso,
    response: Response,
    if_match: str | None = Header(None, alias="If-Match"),
    x_simular: str | None = Header(None, alias="X-Simular"),
    x_clave: str | None = Header(None, alias="X-Clave"),
) -> dict[str, Any]:
    _autorizada(x_clave)
    if x_simular == "limite":
        raise HTTPException(
            429, headers={"Retry-After": "2"}, detail={"error": {"tipo": "limite", "mensaje": "Límite temporal."}}
        )
    if if_match is None:
        raise HTTPException(
            428, detail={"error": {"tipo": "precondicion_requerida", "mensaje": "Se requiere If-Match."}}
        )
    with _conexion() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM caso WHERE id_caso=?", (id_caso,)).fetchone()
        if row is None:
            raise HTTPException(404, detail={"error": {"tipo": "no_encontrado", "mensaje": "Caso inexistente."}})
        if row["id_cliente"] != datos.id_cliente:
            raise HTTPException(
                409, detail={"error": {"tipo": "otra_cuenta", "mensaje": "El caso pertenece a otra cuenta."}}
            )
        if if_match != f'"{row["version"]}"':
            response.headers["ETag"] = f'"{row["version"]}"'
            raise HTTPException(
                412,
                detail={
                    "error": {
                        "tipo": "etag_desactualizado",
                        "mensaje": "El caso cambió.",
                        "version_actual": _salida(row),
                    }
                },
            )
        con.execute(
            "UPDATE caso SET huella=?,contenido=?,version=version+1 WHERE id_caso=?",
            (datos.huella, json.dumps(datos.contenido, ensure_ascii=False), id_caso),
        )
        nuevo = con.execute("SELECT * FROM caso WHERE id_caso=?", (id_caso,)).fetchone()
    response.headers["ETag"] = f'"{nuevo["version"]}"'
    if x_simular == "cortar_respuesta":

        async def interrumpir() -> Any:
            raise OSError("corte simulado después de persistir el caso")
            yield b""

        return StreamingResponse(interrumpir(), media_type="application/json")
    return _salida(nuevo)


@app.get("/control")
def control(x_clave: str | None = Header(None, alias="X-Clave")) -> list[dict[str, Any]]:
    _autorizada(x_clave)
    with _conexion() as con:
        return [_salida(r) for r in con.execute("SELECT * FROM caso ORDER BY id").fetchall()]


@app.post("/control/reiniciar")
def reiniciar(x_clave: str | None = Header(None, alias="X-Clave")) -> dict[str, str]:
    _autorizada(x_clave)
    with _conexion() as con:
        con.execute("DELETE FROM caso")
        con.execute("DELETE FROM sqlite_sequence WHERE name='caso'")
        _sembrar(con)
    return {"estado": "reiniciado"}
