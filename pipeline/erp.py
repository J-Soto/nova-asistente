import csv
import hashlib
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from api.nucleo.db import sesion_ingesta

_DIRECTORIO = Path(__file__).resolve().parents[1] / "datos" / "erp"
_ARCHIVOS = ("clientes.csv", "perfiles.csv", "productos.csv", "pedidos.csv", "equivalencias.csv", "coberturas.csv")
_ESTATUS_PEDIDO = {"registrado", "surtido", "en ruta", "entregado", "cancelado"}


def _leer(nombre: str) -> list[dict[str, str]]:
    with (_DIRECTORIO / nombre).open(encoding="utf-8-sig", newline="") as archivo:
        return list(csv.DictReader(archivo))


def _huella(hoy: date) -> str:
    """Incluye el día: los CSV guardan las fechas como días de distancia, y cada día se recalculan."""
    contenido = b"".join((_DIRECTORIO / nombre).read_bytes() for nombre in _ARCHIVOS)
    return hashlib.sha256(contenido + hoy.isoformat().encode()).hexdigest()


def _validar_tabla(nombre: str, filas: list[dict[str, str]], campo: str) -> None:
    claves = [fila[campo] for fila in filas]
    if any(not clave for clave in claves) or len(set(claves)) != len(claves):
        raise ValueError(f"Hay claves vacías o repetidas en {nombre}.")


def _validar(
    clientes: list[dict[str, str]],
    perfiles: list[dict[str, str]],
    productos: list[dict[str, str]],
    pedidos: list[dict[str, str]],
    equivalencias: list[dict[str, str]],
    coberturas: list[dict[str, str]],
) -> None:
    _validar_tabla("clientes", clientes, "id_cliente")
    _validar_tabla("perfiles", perfiles, "id_actor")
    _validar_tabla("productos", productos, "sku")
    _validar_tabla("pedidos", pedidos, "id_pedido")
    _validar_tabla("equivalencias", equivalencias, "id_cliente")
    _validar_tabla("coberturas", coberturas, "id_cliente")
    ids = {fila["id_cliente"] for fila in clientes}
    skus = {fila["sku"] for fila in productos}
    for fila in perfiles:
        if fila["id_cliente"] and fila["id_cliente"] not in ids:
            raise ValueError(f"Cliente inexistente en perfil {fila['id_actor']}.")
        if fila["rol"] not in {"agente", "cliente"}:
            raise ValueError(f"Rol no válido en perfil {fila['id_actor']}.")
    for fila in (*equivalencias, *coberturas):
        if fila["id_cliente"] not in ids:
            raise ValueError(f"Cliente inexistente en datos auxiliares: {fila['id_cliente']}.")
    for fila in pedidos:
        if fila["id_cliente"] not in ids:
            raise ValueError(f"Cliente inexistente en pedido {fila['id_pedido']}.")
        if fila["estatus"] not in _ESTATUS_PEDIDO:
            raise ValueError(f"Estatus no válido en pedido {fila['id_pedido']}.")
        if fila["sku"] not in skus:
            raise ValueError(f"Producto inexistente en pedido {fila['id_pedido']}.")


def cargar_erp(ahora: datetime | None = None) -> dict[str, object]:
    """Simula la copia del ERP. El pedido «entregado hace 40 días» lo sigue siendo el día de la demo."""
    clientes = _leer("clientes.csv")
    perfiles = _leer("perfiles.csv")
    productos = _leer("productos.csv")
    pedidos = _leer("pedidos.csv")
    equivalencias = _leer("equivalencias.csv")
    coberturas = _leer("coberturas.csv")
    _validar(clientes, perfiles, productos, pedidos, equivalencias, coberturas)
    ahora = ahora or datetime.now(ZoneInfo("America/Mexico_City"))
    corte = ahora - timedelta(minutes=6)
    hoy = ahora.date()
    huella = _huella(hoy)
    id_lote = f"ERP-{huella[:16]}"
    conteos = {"clientes": len(clientes), "productos": len(productos), "pedidos": len(pedidos)}
    with sesion_ingesta() as con:
        con.execute(
            "INSERT INTO lote_carga (id_lote, origen, huella, corte_origen, conteos) VALUES (%s, 'ERP simulado', %s, %s, %s) "
            "ON CONFLICT (id_lote) DO UPDATE SET corte_origen=EXCLUDED.corte_origen, cargado_en=now()",
            (id_lote, huella, corte, Jsonb(conteos)),
        )
        for fila in clientes:
            con.execute(
                "INSERT INTO cliente VALUES (%s, %s, %s, %s) ON CONFLICT (id_cliente) DO UPDATE SET "
                "razon_social=EXCLUDED.razon_social, region=EXCLUDED.region, tipo_contrato=EXCLUDED.tipo_contrato",
                (fila["id_cliente"], fila["razon_social"], fila["region"], fila["tipo_contrato"]),
            )
        for fila in perfiles:
            regiones = [region for region in fila["regiones"].split("|") if region]
            con.execute(
                "INSERT INTO actor (id_actor, nombre, rol, id_cliente) VALUES (%s, %s, %s, %s) ON CONFLICT (id_actor) DO UPDATE SET "
                "nombre=EXCLUDED.nombre, rol=EXCLUDED.rol, id_cliente=EXCLUDED.id_cliente, activo=true",
                (fila["id_actor"], fila["nombre"], fila["rol"], fila["id_cliente"] or None),
            )
            con.execute(
                "DELETE FROM actor_region WHERE id_actor=%s AND NOT region = ANY(%s)", (fila["id_actor"], regiones)
            )
            for region in regiones:
                con.execute(
                    "INSERT INTO actor_region (id_actor, region) VALUES (%s, %s) ON CONFLICT (id_actor, region) DO UPDATE SET vigente=true",
                    (fila["id_actor"], region),
                )
        con.execute(
            "UPDATE actor SET activo=false WHERE NOT id_actor = ANY(%s)", ([fila["id_actor"] for fila in perfiles],)
        )
        for fila in productos:
            existencias = {
                parte.split(":", 1)[0]: int(parte.split(":", 1)[1])
                for parte in fila["existencia_por_sucursal"].split(";")
            }
            con.execute(
                "INSERT INTO producto VALUES (%s, %s, %s, %s, %s) ON CONFLICT (sku) DO UPDATE SET nombre=EXCLUDED.nombre, "
                "categoria=EXCLUDED.categoria, existencia_por_sucursal=EXCLUDED.existencia_por_sucursal, cadena_frio=EXCLUDED.cadena_frio",
                (
                    fila["sku"],
                    fila["nombre"],
                    fila["categoria"],
                    Jsonb(existencias),
                    fila["cadena_frio"].lower() == "true",
                ),
            )
        for fila in equivalencias:
            con.execute(
                "INSERT INTO cliente_equivalencia VALUES (%s, %s, %s) ON CONFLICT (id_cliente) DO UPDATE SET "
                "id_cuenta_crm=EXCLUDED.id_cuenta_crm, estado=EXCLUDED.estado",
                (fila["id_cliente"], fila["id_cuenta_crm"], fila["estado"]),
            )
        for fila in coberturas:
            con.execute(
                "INSERT INTO cobertura_contrato VALUES (%s, %s) ON CONFLICT (id_cliente) DO UPDATE SET estado=EXCLUDED.estado",
                (fila["id_cliente"], fila["estado"]),
            )
        for fila in pedidos:
            base = hoy + timedelta(days=int(fila["dias"]))
            estimada = hoy + timedelta(days=int(fila["dias_estimados"])) if fila["dias_estimados"] else None
            entrega = hoy + timedelta(days=int(fila["dias_entrega"])) if fila["dias_entrega"] else None
            con.execute(
                "INSERT INTO pedido (id_pedido,id_cliente,fecha,estatus,fecha_estimada_entrega,fecha_entrega_real,monto,sku,corte_origen,id_lote) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id_pedido) DO UPDATE SET fecha=EXCLUDED.fecha, "
                "id_cliente=EXCLUDED.id_cliente, estatus=EXCLUDED.estatus, monto=EXCLUDED.monto, sku=EXCLUDED.sku, "
                "fecha_estimada_entrega=EXCLUDED.fecha_estimada_entrega, fecha_entrega_real=EXCLUDED.fecha_entrega_real, "
                "corte_origen=EXCLUDED.corte_origen, id_lote=EXCLUDED.id_lote",
                (
                    fila["id_pedido"],
                    fila["id_cliente"],
                    base,
                    fila["estatus"],
                    estimada,
                    entrega,
                    fila["monto"] or "0",
                    fila["sku"],
                    corte,
                    id_lote,
                ),
            )
        # Lo que ya no viene en el origen deja de valer aquí.
        for tabla, filas in (("cliente_equivalencia", equivalencias), ("cobertura_contrato", coberturas)):
            con.execute(
                f"UPDATE {tabla} SET estado='pendiente' WHERE NOT id_cliente = ANY(%s)",
                ([fila["id_cliente"] for fila in filas],),
            )
        con.execute("DELETE FROM pedido WHERE NOT id_pedido = ANY(%s)", ([fila["id_pedido"] for fila in pedidos],))
    return {"id_lote": id_lote, "conteos": conteos, "corte_origen": corte.isoformat(), "huella": huella}
